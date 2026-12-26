# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Explicit dry-run and assignment backfill for missing device_image target devices."""
from __future__ import annotations

import logging
import stat
from pathlib import Path
from typing import Any

from . import devices, entries, paths, scanner
from .config import Settings
from .sidecar import SidecarError, read_meta, update_meta

log = logging.getLogger(__name__)


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _source_url(meta: dict[str, Any]) -> str:
    source = meta.get("source")
    if not isinstance(source, dict):
        return ""
    return _text(source.get("url")).strip()


def _device_catalog(
    settings: Settings, fallback_devices: tuple[str, ...] | list[str]
) -> devices.DeviceCatalog:
    catalog = devices.load_devices(settings.config_dir)
    if catalog.devices:
        return catalog
    names: list[str] = []
    seen: set[str] = set()
    for raw_name in fallback_devices:
        name = _text(raw_name).strip()
        key = name.casefold()
        if not name or key in seen:
            continue
        seen.add(key)
        names.append(name)
    if not names:
        return catalog
    return devices.DeviceCatalog(tuple(devices.Device(name) for name in names))


def preview_device_backfill(
    settings: Settings, fallback_devices: tuple[str, ...] | list[str] = ()
) -> dict[str, Any]:
    """List device_image entries with missing target_device and a derivable device."""
    result: dict[str, Any] = {
        "available": True,
        "suggestions": [],
        "unmatched": [],
        "errors": [],
    }
    if not settings.archive_root.is_dir():
        result["available"] = False
        return result
    catalog = _device_catalog(settings, fallback_devices)
    for entry_dir in scanner.iter_entry_dirs(settings.archive_root):
        try:
            relative = entry_dir.relative_to(settings.archive_root).as_posix()
        except ValueError as exc:
            result["errors"].append({"path": str(entry_dir), "error": str(exc)})
            continue
        try:
            meta = read_meta(entry_dir)
        except SidecarError as exc:
            result["errors"].append({"path": relative, "error": str(exc)})
            continue
        if meta is None or _text(meta.get("kind")) != "device_image":
            continue
        if _text(meta.get("target_device")).strip():
            continue
        title = _text(meta.get("title")).strip() or entry_dir.name
        source_url = _source_url(meta)
        device = devices.derive_device(
            catalog,
            relative_path=relative,
            entry_name=entry_dir.name,
            title=title,
            source_url=source_url,
        )
        item = {"path": relative, "title": title, "entry_name": entry_dir.name}
        if device is None:
            result["unmatched"].append(item)
        else:
            result["suggestions"].append({**item, "device": device})
    return result


def _entry_folder(archive_root: Path, relative: str) -> Path:
    folder = paths.safe_child(archive_root, relative)
    parts = folder.relative_to(archive_root).parts
    current = archive_root
    info: Any = None
    for part in parts:
        current = current / part
        try:
            info = current.lstat()
        except OSError as exc:
            raise ValueError("entry folder not found") from exc
        if stat.S_ISLNK(info.st_mode):
            raise ValueError("symlinked entry paths are not supported")
    if info is None or not stat.S_ISDIR(info.st_mode):
        raise ValueError("entry path is not a folder")
    return folder


def _clean_device(catalog: devices.DeviceCatalog, value: Any) -> str:
    raw = _text(value).strip()
    if not raw:
        raise ValueError("target device must not be empty")
    if len(raw) > devices.MAX_DEVICE_NAME_LENGTH:
        raise ValueError(
            f"target device must be at most {devices.MAX_DEVICE_NAME_LENGTH} characters"
        )
    if any(ord(char) < 32 or ord(char) == 127 for char in raw):
        raise ValueError("target device contains control characters")
    device = devices.canonical_device(catalog, raw)
    if device is None:
        raise ValueError("invalid target device")
    return device


def apply_device_backfill(
    settings: Settings,
    assignments: list[dict[str, Any]],
    fallback_devices: tuple[str, ...] | list[str] = (),
) -> dict[str, Any]:
    """Write explicitly submitted target_device assignments, preserving meta keys."""
    result: dict[str, Any] = {
        "available": True,
        "applied": [],
        "skipped": [],
        "failed": [],
    }
    if not settings.archive_root.is_dir():
        result["available"] = False
        return result
    catalog = _device_catalog(settings, fallback_devices)
    with entries.ENTRY_LOCK:
        for assignment in assignments:
            if not isinstance(assignment, dict):
                continue
            relative = _text(assignment.get("path"))
            raw_device = _text(assignment.get("device"))
            if not raw_device.strip():
                continue
            try:
                device = _clean_device(catalog, raw_device)
            except ValueError as exc:
                result["failed"].append({"path": relative, "error": str(exc)})
                continue
            try:
                folder = _entry_folder(settings.archive_root, relative)
                meta = read_meta(folder)
            except (ValueError, SidecarError) as exc:
                result["failed"].append({"path": relative, "error": str(exc)})
                continue
            if (
                meta is None
                or _text(meta.get("kind")) != "device_image"
                or _text(meta.get("target_device")).strip()
            ):
                result["skipped"].append({"path": relative, "reason": "metadata changed"})
                continue
            try:
                update_meta(folder, {"target_device": device})
            except SidecarError as exc:
                log.warning("could not assign device for %s: %s", relative, exc)
                result["failed"].append({"path": relative, "error": str(exc)})
                continue
            result["applied"].append({"path": relative, "device": device})
            if not scanner.index_entry(settings.archive_root, folder):
                log.warning("assigned %s but index update failed", relative)
    return result
