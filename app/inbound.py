# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Lists inbound items and categorizes them into the archive taxonomy."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import stat
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import guides, scanner, search
from .aria2 import Aria2Client, Aria2Error
from .config import Settings, ensure_inbound_dir
from .db import session_scope
from .locations import LOCAL, LocationError, require_location, root_for
from .models import (
    DIRECT_TAXONOMY_GROUPS,
    ENTRY_KINDS,
    TAXONOMY_GROUPS,
    decode_job_items,
)
from .paths import relative_inbound_path, safe_child, validate_segment
from .sidecar import SidecarError, read_meta, update_meta

log = logging.getLogger(__name__)
_ARCHIVE_SUFFIXES = frozenset({".zip", ".7z", ".rar"})
_IMAGE_SUFFIXES = frozenset({".iso", ".img"})
_INBOUND_IGNORED_NAMES = frozenset({".DS_Store", "@eaDir", "#recycle"})
_CATEGORIZE_LOCK = threading.Lock()
MAX_DEVICE_LENGTH = 100
ACTIVE_STATUS_TIMEOUT = 2.0
_ACTIVE_STATUS_KEYS = ("gid", "status", "dir", "files", "followedBy")
INBOUND_SIZE_TTL = 30.0
INBOUND_SIZE_CACHE_MAX = 128
_SIZE_CACHE: OrderedDict[str, tuple[tuple[int, int, int, int], int, float]] = OrderedDict()
_SIZE_CACHE_LOCK = threading.Lock()


class InboundError(RuntimeError):
    """Base error for inbound listing and categorization."""


class InboundValidationError(InboundError):
    """User input or an inbound item is invalid."""


class InboundConflict(InboundError):
    """A target already exists or an item is still in use."""


class InboundNotFound(InboundError):
    """The inbound item does not exist."""


@dataclass(frozen=True)
class InboundItem:
    name: str
    is_dir: bool
    size_bytes: int
    modified_at: str
    source_url: str | None = None
    source_title: str = ""


def _parse_datetime(timestamp: str) -> datetime | None:
    try:
        value = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def human_age(timestamp: str, now: datetime | None = None) -> str:
    """Format an ISO UTC timestamp as a short relative age."""
    value = _parse_datetime(timestamp)
    if value is None:
        return timestamp
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    seconds = max(int((current - value).total_seconds()), 0)
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"


def _format_utc(timestamp: float) -> str:
    value = datetime.fromtimestamp(timestamp, timezone.utc).replace(microsecond=0)
    return value.isoformat().replace("+00:00", "Z")


def _path_size(path: Path) -> int:
    try:
        info = path.lstat()
    except OSError:
        return 0
    if stat.S_ISREG(info.st_mode):
        return info.st_size
    if not stat.S_ISDIR(info.st_mode):
        return 0
    total = 0
    for current, dirs, files in os.walk(path, followlinks=False):
        dirs[:] = [
            name for name in dirs if not os.path.islink(os.path.join(current, name))
        ]
        for name in files:
            try:
                item_info = os.lstat(os.path.join(current, name))
            except OSError:
                continue
            if stat.S_ISREG(item_info.st_mode):
                total += item_info.st_size
    return total


def _cached_dir_size(path: Path, info: os.stat_result) -> int:
    key = str(path)
    signature = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)
    now = time.monotonic()
    with _SIZE_CACHE_LOCK:
        entry = _SIZE_CACHE.get(key)
        if (
            entry is not None
            and entry[0] == signature
            and now - entry[2] <= INBOUND_SIZE_TTL
        ):
            _SIZE_CACHE.move_to_end(key)
            return entry[1]
        if entry is not None:
            _SIZE_CACHE.pop(key, None)
    size = _path_size(path)
    with _SIZE_CACHE_LOCK:
        _SIZE_CACHE[key] = (signature, size, now)
        _SIZE_CACHE.move_to_end(key)
        while len(_SIZE_CACHE) > INBOUND_SIZE_CACHE_MAX:
            _SIZE_CACHE.popitem(last=False)
    return size


def _parse_files(raw: Any) -> list[str]:
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return [item for item in parsed if isinstance(item, str)]


def _load_done_sources() -> dict[str, dict[str, Any]]:
    try:
        with session_scope() as conn:
            rows = conn.execute(
                "SELECT id, url, title, note, guide_url, files, items FROM jobs "
                "WHERE status = 'done' ORDER BY id DESC"
            ).fetchall()
    except Exception as exc:  # noqa: BLE001
        log.warning("could not load finished jobs: %s", exc)
        return {}
    sources: dict[str, dict[str, Any]] = {}
    for row in rows:
        files = _parse_files(row["files"])
        job = {
            "id": row["id"],
            "url": row["url"] or "",
            "title": row["title"] or "",
            "note": row["note"] or "",
            "guide_url": row["guide_url"] or "",
            "files": files,
            "multi": len(decode_job_items(row)) > 1,
        }
        for relative in files:
            top_level = relative.split("/", 1)[0]
            if top_level:
                sources.setdefault(top_level, job)
    return sources


def _find_source(
    item_name: str, sources: dict[str, dict[str, Any]]
) -> dict[str, Any] | None:
    return sources.get(item_name)


def _is_active(name: str, active_paths: set[str]) -> bool:
    return name in active_paths or any(
        path.startswith(name + "/") for path in active_paths
    )


def scan_inbound(settings: Settings, active_paths: set[str] | None = None) -> list[InboundItem]:
    """List direct children of _inbound with size, source and modification time."""
    if not ensure_inbound_dir(settings):
        return []
    inbound = settings.inbound_dir
    active = active_paths or set()
    sources = _load_done_sources()
    try:
        with os.scandir(inbound) as iterator:
            names = sorted((entry.name for entry in iterator), key=str.casefold)
    except OSError as exc:
        log.warning("cannot list inbound directory %s: %s", inbound, exc)
        return []
    items: list[InboundItem] = []
    for name in names:
        if (
            name in _INBOUND_IGNORED_NAMES
            or name.endswith(".aria2")
            or _is_active(name, active)
        ):
            continue
        path = inbound / name
        try:
            info = path.lstat()
        except OSError:
            continue
        if stat.S_ISLNK(info.st_mode):
            continue
        if stat.S_ISDIR(info.st_mode):
            is_dir = True
        elif stat.S_ISREG(info.st_mode):
            is_dir = False
        else:
            continue
        source = _find_source(name, sources)
        size_bytes = _cached_dir_size(path, info) if is_dir else info.st_size
        items.append(
            InboundItem(
                name=name,
                is_dir=is_dir,
                size_bytes=size_bytes,
                modified_at=_format_utc(info.st_mtime),
                source_url=(source["url"] or None) if source else None,
                source_title=(source["title"] if source else "") or "",
            )
        )
    return items


async def _active_gid_paths(
    settings: Settings, client: Aria2Client, gid: str
) -> list[str]:
    async def fetch() -> Any:
        status = await client.tell_status(
            gid, keys=_ACTIVE_STATUS_KEYS, timeout=ACTIVE_STATUS_TIMEOUT
        )
        if len(status.followed_by) == 1:
            status = await client.tell_status(
                status.followed_by[0],
                keys=_ACTIVE_STATUS_KEYS,
                timeout=ACTIVE_STATUS_TIMEOUT,
            )
        return status

    try:
        status = await asyncio.wait_for(fetch(), timeout=ACTIVE_STATUS_TIMEOUT)
    except TimeoutError:
        log.warning("active download check timed out for %s", gid)
        return []
    except Aria2Error as exc:
        log.warning("active download check failed for %s: %s", gid, exc)
        return []
    paths: list[str] = []
    for raw in status.files:
        try:
            paths.append(
                relative_inbound_path(settings.inbound_dir, status.directory, raw)
            )
        except ValueError:
            log.warning("ignoring aria2 file outside inbound directory: %s", raw)
    return paths


async def active_inbound_paths(settings: Settings, client: Aria2Client) -> set[str]:
    """Return paths in _inbound currently reported by running aria2 jobs."""
    try:
        with session_scope() as conn:
            rows = conn.execute(
                "SELECT gid, title, items, url, status, total_bytes, completed_bytes, "
                "error, files FROM jobs WHERE status = 'running'"
            ).fetchall()
    except Exception as exc:  # noqa: BLE001
        log.warning("could not load running jobs: %s", exc)
        return set()
    paths: set[str] = set()
    gids: set[str] = set()
    for row in rows:
        items = decode_job_items(row)
        if len(items) > 1 and row["title"]:
            paths.add(str(row["title"]))
        gids.update(item["gid"] for item in items if item["gid"])
        if row["gid"]:
            gids.add(str(row["gid"]))
    if gids:
        results = await asyncio.gather(
            *(_active_gid_paths(settings, client, gid) for gid in sorted(gids))
        )
        for gid_paths in results:
            paths.update(gid_paths)
    return paths


async def list_inbound(settings: Settings, client: Aria2Client) -> list[InboundItem]:
    """List inbound items, hiding files of active aria2 downloads."""
    active = await active_inbound_paths(settings, client)
    return await asyncio.to_thread(scan_inbound, settings, active)


def _validate_segment(
    value: str,
    label: str,
    *,
    strip: bool = True,
    max_length: int = 150,
    allow_hidden_prefix: bool = False,
) -> str:
    try:
        return validate_segment(
            value,
            label,
            strip=strip,
            max_length=max_length,
            allow_hidden_prefix=allow_hidden_prefix,
        )
    except ValueError as exc:
        raise InboundValidationError(str(exc)) from exc


def _entry_name(item: str, is_dir: bool) -> str:
    raw = item if is_dir else Path(item).stem
    cleaned = raw.lstrip("_. \t\r\n")
    if not cleaned:
        raise InboundValidationError("entry name is not allowed")
    return _validate_segment(cleaned, "entry name")


def normalize_category(
    platform: str | None, kind: str | None, group: str | None
) -> tuple[str, str, str] | None:
    """Validate an optional platform/kind/group triple; all three or none."""
    values = [value.strip() if isinstance(value, str) else "" for value in (platform, kind, group)]
    if not any(values):
        return None
    if not all(values):
        raise InboundValidationError("platform, kind and group must be set together")
    platform_name = _validate_segment(values[0], "platform")
    if values[1] not in ENTRY_KINDS:
        raise InboundValidationError("invalid kind")
    if values[2] not in TAXONOMY_GROUPS:
        raise InboundValidationError("invalid target group")
    if values[1] == "device_installation" and values[2] != "12_Device_Installations":
        raise InboundValidationError(
            "device_installation requires target group 12_Device_Installations"
        )
    if values[2] == "12_Device_Installations" and values[1] != "device_installation":
        raise InboundValidationError(
            "target group 12_Device_Installations requires kind device_installation"
        )
    return platform_name, values[1], values[2]


def _packaging(is_dir: bool, name: str) -> str:
    if is_dir:
        return "folder"
    suffix = Path(name).suffix.lower()
    if suffix in _ARCHIVE_SUFFIXES:
        return "archive"
    if suffix in _IMAGE_SUFFIXES:
        return "image"
    return "file"


def _target_dir(
    archive_root: Path,
    group: str,
    folder_segment: str,
    entry_name: str,
    *,
    direct: bool = False,
) -> tuple[Path, Path, Path]:
    group_dir = safe_child(archive_root, group)
    if direct:
        segment_dir = group_dir
        entry_dir = safe_child(group_dir, entry_name)
        parents = (group_dir,)
    else:
        segment_dir = safe_child(group_dir, folder_segment)
        entry_dir = safe_child(segment_dir, entry_name)
        parents = (group_dir, segment_dir)
    for parent in parents:
        if os.path.lexists(parent) and not parent.is_dir():
            raise InboundConflict(f"target parent is not a folder: {parent.name}")
    relative = entry_dir.relative_to(archive_root).as_posix()
    if os.path.lexists(entry_dir):
        raise InboundConflict(f"target already exists: {relative}")
    return group_dir, segment_dir, entry_dir


def _rollback_move(source_path: Path, moved_to: Path, target_dir: Path, is_dir: bool) -> None:
    try:
        if os.path.lexists(source_path):
            log.error("cannot roll back move, source exists again: %s", source_path)
            return
        if is_dir:
            os.rename(moved_to, source_path)
        else:
            os.rename(moved_to, source_path)
            os.rmdir(target_dir)
    except OSError as exc:
        log.error("rollback failed for %s: %s", moved_to, exc)


def normalize_target_device(value: str | None) -> str | None:
    """Trim and validate an optional target_device override."""
    cleaned = (value or "").strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_DEVICE_LENGTH:
        raise InboundValidationError(
            f"target device must be at most {MAX_DEVICE_LENGTH} characters"
        )
    if any(ord(char) < 32 or ord(char) == 127 for char in cleaned):
        raise InboundValidationError("target device must not contain control characters")
    return cleaned


def _categorize_locked(
    settings: Settings,
    item: str,
    platform: str,
    kind: str,
    group: str,
    target_device: str = "",
    location: str = LOCAL,
) -> dict[str, Any]:
    target_root = root_for(settings, location)
    if not target_root.is_dir():
        raise InboundError("target archive location is not available")
    source_path = safe_child(settings.inbound_dir, item, allow_hidden=True)
    try:
        info = source_path.lstat()
    except OSError as exc:
        raise InboundNotFound("inbound item not found") from exc
    if stat.S_ISLNK(info.st_mode):
        raise InboundValidationError("symlinked items are not supported")
    if stat.S_ISDIR(info.st_mode):
        is_dir = True
    elif stat.S_ISREG(info.st_mode):
        is_dir = False
    else:
        raise InboundValidationError("inbound item must be a regular file or folder")
    if is_dir:
        try:
            read_meta(source_path)
        except SidecarError as exc:
            raise InboundValidationError(f"cannot categorize: {exc}") from exc
    entry_name = _entry_name(item, is_dir)
    override = normalize_target_device(target_device)
    clean_device = (
        search.canonical_target_device(override) if override is not None else None
    )
    if group == "12_Device_Installations":
        if clean_device is None:
            raise InboundValidationError("target_device is required for device installations")
        folder_segment = _validate_segment(clean_device, "target device")
    else:
        folder_segment = platform
    group_dir, segment_dir, target_dir = _target_dir(
        target_root,
        group,
        folder_segment,
        entry_name,
        direct=group in DIRECT_TAXONOMY_GROUPS,
    )
    size_bytes = _path_size(source_path)
    packaging = _packaging(is_dir, item)
    source_job = _find_source(item, _load_done_sources())
    title = (
        source_job["title"].strip()
        if source_job and source_job["title"].strip()
        else entry_name
    )
    notes = source_job["note"] if source_job else ""
    source_url = (
        None
        if source_job and source_job.get("multi")
        else ((source_job["url"] or None) if source_job else None)
    )
    guide_url = (source_job["guide_url"] or "").strip() if source_job else ""
    fields: dict[str, Any] = {
        "schema": 1,
        "title": title,
        "kind": kind,
        "platform": platform,
        "target_device": clean_device,
        "packaging": packaging,
        "needs_extract": False,
        "size_bytes": size_bytes,
        "source": {
            "url": source_url,
            "added": datetime.now(timezone.utc).date().isoformat(),
        },
        "tags": [],
        "no_usb": False,
        "duplicate_of": None,
        "notes": notes,
    }
    if guide_url:
        try:
            fields["getting_started"] = guides.initial_guide_meta(guide_url)
        except guides.GuideError as exc:
            log.warning("ignoring invalid guide URL on source job: %s", exc)
            guide_url = ""
    created_entry_dir = False
    try:
        group_dir.mkdir(parents=True, exist_ok=True)
        segment_dir.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(target_dir):
            relative = target_dir.relative_to(target_root).as_posix()
            raise InboundConflict(f"target already exists: {relative}")
        if is_dir:
            os.rename(source_path, target_dir)
            moved_to = target_dir
        else:
            target_dir.mkdir()
            created_entry_dir = True
            moved_to = target_dir / item
            os.rename(source_path, moved_to)
    except InboundConflict:
        raise
    except FileExistsError as exc:
        raise InboundConflict(f"target already exists: {entry_name}") from exc
    except OSError as exc:
        if created_entry_dir:
            try:
                os.rmdir(target_dir)
            except OSError:
                pass
        raise InboundError(f"could not move inbound item: {exc}") from exc
    try:
        update_meta(target_dir, fields)
    except SidecarError as exc:
        _rollback_move(source_path, moved_to, target_dir, is_dir)
        raise InboundError(f"could not write meta.yaml: {exc}") from exc
    if not scanner.index_entry(target_root, target_dir, location):
        log.warning("categorized %s but index update failed", target_dir)
    return {
        "location": location,
        "path": target_dir.relative_to(target_root).as_posix(),
        "entry_name": entry_name,
        "title": title,
        "kind": kind,
        "platform": platform,
        "target_device": clean_device,
        "packaging": packaging,
        "size_bytes": size_bytes,
        "source_url": source_url,
        "notes": notes,
        "guide_url": guide_url,
    }


async def categorize_item(
    settings: Settings,
    client: Aria2Client,
    item: str,
    platform: str,
    kind: str,
    group: str,
    target_device: str = "",
    *,
    location: str = LOCAL,
) -> dict[str, Any]:
    """Move one inbound item into the taxonomy, write meta.yaml and update the index."""
    category = normalize_category(platform, kind, group)
    if category is None:
        raise InboundValidationError("platform, kind and group must be set together")
    try:
        clean_location = require_location(settings, location)
    except LocationError as exc:
        raise InboundValidationError(str(exc)) from exc
    platform_name = search.canonical_platform(_validate_segment(category[0], "platform"))
    item_name = _validate_segment(
        item, "item", strip=False, max_length=255, allow_hidden_prefix=True
    )
    active = await active_inbound_paths(settings, client)
    if _is_active(item_name, active):
        raise InboundConflict("item is still being downloaded")
    with _CATEGORIZE_LOCK:
        return _categorize_locked(
            settings,
            item_name,
            platform_name,
            category[1],
            category[2],
            target_device,
            clean_location,
        )
