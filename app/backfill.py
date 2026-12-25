# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Explicit dry-run and apply backfill for missing device_image target devices."""
from __future__ import annotations

import logging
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


def preview_device_backfill(settings: Settings) -> dict[str, Any]:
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
    catalog = devices.load_devices(settings.config_dir)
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


def apply_device_backfill(settings: Settings) -> dict[str, Any]:
    """Write derived target_device values for previewed candidates, preserving meta keys."""
    preview = preview_device_backfill(settings)
    result: dict[str, Any] = {
        "available": preview["available"],
        "applied": [],
        "skipped": [],
        "failed": list(preview["errors"]),
        "unmatched": preview["unmatched"],
    }
    if not preview["available"]:
        return result
    with entries.ENTRY_LOCK:
        for suggestion in preview["suggestions"]:
            relative = suggestion["path"]
            try:
                folder = paths.safe_child(settings.archive_root, relative)
                meta = read_meta(folder)
            except (ValueError, SidecarError) as exc:
                result["failed"].append({"path": relative, "error": str(exc)})
                continue
            if (
                meta is None
                or _text(meta.get("kind")) != "device_image"
                or _text(meta.get("target_device")).strip()
            ):
                result["skipped"].append({"path": relative})
                continue
            device = suggestion["device"]
            try:
                update_meta(folder, {"target_device": device})
            except SidecarError as exc:
                log.warning("could not backfill device for %s: %s", relative, exc)
                result["failed"].append({"path": relative, "error": str(exc)})
                continue
            result["applied"].append({"path": relative, "device": device})
            if not scanner.index_entry(settings.archive_root, folder):
                log.warning("backfilled %s but index update failed", relative)
    return result
