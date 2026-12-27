# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Explicit dry-run and assignment backfill for missing device_image target devices."""
from __future__ import annotations

import logging
import stat
from pathlib import Path
from typing import Any

from . import entries, paths, scanner, search
from .config import Settings
from .locations import LOCAL, LocationError, configured_locations, require_location
from .sidecar import SidecarError, read_meta, update_meta

log = logging.getLogger(__name__)


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def preview_device_backfill(settings: Settings) -> dict[str, Any]:
    """List device_image entries with a missing target_device."""
    result: dict[str, Any] = {
        "available": True,
        "items": [],
        "errors": [],
    }
    roots = [
        (item.id, item.root)
        for item in configured_locations(settings)
        if item.root.is_dir()
    ]
    if not roots:
        result["available"] = False
        return result
    for location, root in roots:
        for entry_dir in scanner.iter_entry_dirs(root):
            try:
                relative = entry_dir.relative_to(root).as_posix()
            except ValueError as exc:
                result["errors"].append(
                    {"location": location, "path": str(entry_dir), "error": str(exc)}
                )
                continue
            try:
                meta = read_meta(entry_dir)
            except SidecarError as exc:
                result["errors"].append(
                    {"location": location, "path": relative, "error": str(exc)}
                )
                continue
            if meta is None or _text(meta.get("kind")) != "device_image":
                continue
            if _text(meta.get("target_device")).strip():
                continue
            title = _text(meta.get("title")).strip() or entry_dir.name
            result["items"].append(
                {
                    "location": location,
                    "path": relative,
                    "title": title,
                    "entry_name": entry_dir.name,
                }
            )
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


def _clean_device(value: Any) -> str:
    raw = _text(value).strip()
    if not raw:
        raise ValueError("target device must not be empty")
    if len(raw) > entries.MAX_DEVICE_LENGTH:
        raise ValueError(
            f"target device must be at most {entries.MAX_DEVICE_LENGTH} characters"
        )
    if any(ord(char) < 32 or ord(char) == 127 for char in raw):
        raise ValueError("target device contains control characters")
    return search.canonical_target_device(raw)


def apply_device_backfill(
    settings: Settings,
    assignments: list[dict[str, Any]],
) -> dict[str, Any]:
    """Write explicitly submitted target_device assignments, preserving meta keys."""
    result: dict[str, Any] = {
        "available": True,
        "applied": [],
        "skipped": [],
        "failed": [],
    }
    available_roots = [
        item for item in configured_locations(settings) if item.root.is_dir()
    ]
    if not available_roots:
        result["available"] = False
        return result
    with entries.ENTRY_LOCK:
        for assignment in assignments:
            if not isinstance(assignment, dict):
                continue
            relative = _text(assignment.get("path"))
            raw_device = _text(assignment.get("device"))
            if not raw_device.strip():
                continue
            try:
                location = require_location(settings, _text(assignment.get("location")) or LOCAL)
            except LocationError as exc:
                result["failed"].append({"path": relative, "error": str(exc)})
                continue
            root = settings.cloud_root if location == "cloud" else settings.archive_root
            assert root is not None
            if not root.is_dir():
                result["failed"].append(
                    {"path": relative, "error": "archive location is not available"}
                )
                continue
            try:
                device = _clean_device(raw_device)
            except ValueError as exc:
                result["failed"].append({"path": relative, "error": str(exc)})
                continue
            try:
                folder = _entry_folder(root, relative)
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
            result["applied"].append(
                {"path": relative, "location": location, "device": device}
            )
            if not scanner.index_entry(root, folder, location):
                log.warning("assigned %s but index update failed", relative)
    return result
