# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Loads and updates meta.yaml entries and refreshes their index rows."""
from __future__ import annotations

import errno
import logging
import os
import re
import stat
import threading
from pathlib import Path
from typing import Any

from . import guides, scanner, search
from .config import Settings
from .db import session_scope
from .locations import LOCAL, LocationError, configured_locations, require_location, root_for
from .models import DIRECT_TAXONOMY_GROUPS, ENTRY_KINDS, PACKAGING_VALUES
from .paths import safe_child, validate_segment
from .sidecar import SidecarError, read_meta, update_meta

log = logging.getLogger(__name__)
ENTRY_LOCK = threading.Lock()
MAX_TITLE_LENGTH = 200
MAX_DEVICE_LENGTH = 100
MAX_DUPLICATE_LENGTH = 500
MAX_NOTES_LENGTH = 5000
MAX_TAGS = 50
MAX_TAG_LENGTH = 100


class EntryError(RuntimeError):
    """Base error for entry metadata operations."""


class EntryNotFound(EntryError):
    """The entry folder or its meta.yaml does not exist."""


class EntryValidationError(EntryError):
    """The entry path or submitted metadata is invalid."""


def _text(value: Any) -> str:
    return "" if value is None else value if isinstance(value, str) else str(value)


def _to_int(value: Any) -> int:
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return 0


def _entry_folder(archive_root: Path, relative_path: str) -> Path:
    if not isinstance(relative_path, str) or not relative_path:
        raise EntryValidationError("entry path must not be empty")
    try:
        folder = safe_child(archive_root, relative_path)
        parts = folder.relative_to(archive_root).parts
    except ValueError as exc:
        raise EntryValidationError("invalid entry path") from exc
    current = archive_root
    for part in parts:
        current = current / part
        try:
            info = current.lstat()
        except OSError as exc:
            raise EntryNotFound("entry folder not found") from exc
        if stat.S_ISLNK(info.st_mode):
            raise EntryValidationError("symlinked entry paths are not supported")
    if not stat.S_ISDIR(info.st_mode):
        raise EntryValidationError("entry path is not a folder")
    return folder


def _read_existing(folder: Path) -> dict[str, Any]:
    try:
        meta = read_meta(folder)
    except SidecarError as exc:
        raise EntryValidationError(str(exc)) from exc
    if meta is None:
        raise EntryNotFound("entry has no meta.yaml")
    return meta


def _load_folder(
    archive_root: Path,
    relative_path: str,
    folder: Path,
    location: str = LOCAL,
) -> dict[str, Any]:
    meta = _read_existing(folder)
    raw_tags = meta.get("tags")
    tags = [tag for tag in raw_tags if isinstance(tag, str)] if isinstance(raw_tags, list) else []
    source = meta.get("source") if isinstance(meta.get("source"), dict) else {}
    return {
        "location": location,
        "path": folder.relative_to(archive_root).as_posix(),
        "folder_name": folder.name,
        "title": _text(meta.get("title")).strip() or folder.name,
        "kind": _text(meta.get("kind")),
        "platform": _text(meta.get("platform")),
        "target_device": _text(meta.get("target_device")),
        "packaging": _text(meta.get("packaging")),
        "needs_extract": meta.get("needs_extract") is True,
        "size_bytes": _to_int(meta.get("size_bytes")),
        "source_url": _text(source.get("url")),
        "source_added": _text(source.get("added")),
        "tags": tags,
        "tags_text": ", ".join(tags),
        "no_usb": meta.get("no_usb") is True,
        "has_guide": guides.has_guide(folder, meta),
        "duplicate_of": _text(meta.get("duplicate_of")),
        "notes": _text(meta.get("notes")),
    }


def load_entry(
    archive_root: Path, relative_path: str, location: str = LOCAL
) -> dict[str, Any]:
    """Return normalized editable and read-only metadata for one entry."""
    folder = _entry_folder(archive_root, relative_path)
    return _load_folder(archive_root, relative_path, folder, location)


def _validate_title(title: str) -> str:
    cleaned = (title or "").strip()
    if not cleaned:
        raise EntryValidationError("title must not be empty")
    if len(cleaned) > MAX_TITLE_LENGTH:
        raise EntryValidationError(f"title must be at most {MAX_TITLE_LENGTH} characters")
    if any(ord(char) < 32 or ord(char) == 127 for char in cleaned):
        raise EntryValidationError("title must not contain control characters")
    return cleaned


def _validate_optional(value: str, label: str, max_length: int) -> str | None:
    cleaned = (value or "").strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise EntryValidationError(f"{label} must be at most {max_length} characters")
    if "\x00" in cleaned or any(ord(char) < 32 for char in cleaned):
        raise EntryValidationError(f"{label} must not contain control characters")
    return cleaned


def _parse_tags(value: str) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()
    for raw in (value or "").split(","):
        tag = re.sub(r"\s+", " ", raw).strip()
        if not tag:
            continue
        if len(tag) > MAX_TAG_LENGTH:
            raise EntryValidationError(f"tag must be at most {MAX_TAG_LENGTH} characters")
        if "\x00" in tag or any(ord(char) < 32 for char in tag):
            raise EntryValidationError("tag must not contain control characters")
        key = tag.casefold()
        if key in seen:
            continue
        seen.add(key)
        tags.append(tag)
    if len(tags) > MAX_TAGS:
        raise EntryValidationError(f"at most {MAX_TAGS} tags are allowed")
    return tags


def _validate_platform(platform: str) -> str:
    try:
        return validate_segment(platform, "platform")
    except ValueError as exc:
        raise EntryValidationError(str(exc)) from exc


def _move_entry(
    archive_root: Path,
    folder: Path,
    relative: Path,
    folder_segment: str,
    fields: dict[str, Any],
    location: str = LOCAL,
) -> tuple[Path, Path]:
    parts = relative.parts
    if len(parts) < 3:
        raise EntryValidationError(
            "entry move requires a <group>/<folder>/<entry> path"
        )
    target_parts = (parts[0], folder_segment, *parts[2:])
    target_rel = Path(*target_parts)
    target_dir = archive_root.joinpath(*target_parts)
    segment_dir = archive_root / parts[0] / folder_segment
    created_segment_dir = False
    if os.path.lexists(segment_dir):
        if segment_dir.is_symlink() or not segment_dir.is_dir():
            raise EntryValidationError("target folder path is not a folder")
        if os.path.lexists(target_dir):
            raise EntryValidationError(f"target already exists: {target_rel.as_posix()}")
    else:
        try:
            segment_dir.mkdir()
        except OSError as exc:
            raise EntryValidationError(f"could not create target folder: {exc}") from exc
        created_segment_dir = True
    try:
        os.rename(folder, target_dir)
    except OSError as exc:
        if created_segment_dir:
            try:
                segment_dir.rmdir()
            except OSError:
                log.warning("could not remove created target folder %s", segment_dir)
        raise EntryValidationError(f"could not move entry: {exc}") from exc
    try:
        update_meta(target_dir, fields)
    except SidecarError as exc:
        try:
            os.rename(target_dir, folder)
        except OSError as rollback_exc:
            log.error("rollback failed for %s: %s", target_dir, rollback_exc)
        else:
            if created_segment_dir:
                try:
                    segment_dir.rmdir()
                except OSError:
                    log.warning("could not remove created target folder %s", segment_dir)
        raise EntryValidationError(f"could not write meta.yaml: {exc}") from exc
    if not scanner.remove_entry(relative.as_posix(), location):
        log.warning("moved %s but old index row removal failed", folder)
    if not scanner.index_entry(archive_root, target_dir, location):
        log.warning("moved %s but index update failed", target_dir)
    return target_rel, target_dir


def update_entry(
    archive_root: Path,
    relative_path: str,
    *,
    title: str,
    kind: str,
    platform: str,
    packaging: str,
    tags_text: str,
    notes: str,
    target_device: str,
    duplicate_of: str,
    no_usb: bool,
    needs_extract: bool,
    location: str = LOCAL,
) -> dict[str, Any]:
    """Validate editable fields, write meta.yaml atomically and refresh the index."""
    clean_title = _validate_title(title)
    clean_kind = (kind or "").strip()
    if clean_kind not in ENTRY_KINDS:
        raise EntryValidationError("invalid kind")
    clean_platform = _validate_platform(platform)
    clean_packaging = (packaging or "").strip()
    if clean_packaging not in PACKAGING_VALUES:
        raise EntryValidationError("invalid packaging")
    clean_tags = _parse_tags(tags_text)
    clean_notes = (notes or "").strip()
    if len(clean_notes) > MAX_NOTES_LENGTH:
        raise EntryValidationError(f"notes must be at most {MAX_NOTES_LENGTH} characters")
    if "\x00" in clean_notes:
        raise EntryValidationError("notes must not contain NUL bytes")
    clean_device = _validate_optional(target_device, "target device", MAX_DEVICE_LENGTH)
    clean_duplicate = _validate_optional(duplicate_of, "duplicate_of", MAX_DUPLICATE_LENGTH)
    with ENTRY_LOCK:
        folder = _entry_folder(archive_root, relative_path)
        meta = _read_existing(folder)
        current_platform = _text(meta.get("platform"))
        clean_platform = search.canonical_platform(clean_platform)
        if clean_device is not None:
            clean_device = search.canonical_target_device(clean_device)
        fields: dict[str, Any] = {
            "title": clean_title,
            "kind": clean_kind,
            "platform": clean_platform,
            "packaging": clean_packaging,
            "target_device": clean_device,
            "tags": clean_tags,
            "notes": clean_notes,
            "no_usb": bool(no_usb),
            "needs_extract": bool(needs_extract),
            "duplicate_of": clean_duplicate,
        }
        relative = folder.relative_to(archive_root)
        parts = relative.parts
        group_name = parts[0] if parts else ""
        if clean_kind == "device_installation" and group_name != "12_Device_Installations":
            raise EntryValidationError(
                "device_installation requires target group 12_Device_Installations"
            )
        if group_name == "12_Device_Installations":
            if clean_kind != "device_installation":
                raise EntryValidationError(
                    "target group 12_Device_Installations requires kind device_installation"
                )
            if clean_device is None:
                raise EntryValidationError("target device is required for device installations")
            try:
                clean_device = validate_segment(clean_device, "target device")
            except ValueError as exc:
                raise EntryValidationError(str(exc)) from exc
            fields["target_device"] = clean_device
        platform_changed = clean_platform.casefold() != current_platform.casefold()
        if group_name == "12_Device_Installations":
            folder_segment = clean_device or ""
            move_needed = (
                len(parts) < 3 or folder_segment.casefold() != parts[1].casefold()
            )
        elif group_name in DIRECT_TAXONOMY_GROUPS:
            move_needed = False
        else:
            folder_segment = clean_platform
            move_needed = platform_changed and (
                len(parts) < 3 or clean_platform.casefold() != parts[1].casefold()
            )
        if move_needed:
            target_rel, target_dir = _move_entry(
                archive_root, folder, relative, folder_segment, fields, location
            )
            return _load_folder(
                archive_root, target_rel.as_posix(), target_dir, location
            )
        try:
            update_meta(folder, fields)
        except SidecarError as exc:
            raise EntryValidationError(f"could not write meta.yaml: {exc}") from exc
        if not scanner.index_entry(archive_root, folder, location):
            log.warning("updated %s but index update failed", folder)
        return _load_folder(archive_root, relative_path, folder, location)


def set_entry_no_usb(
    archive_root: Path,
    relative_path: str,
    no_usb: bool,
    location: str = LOCAL,
) -> dict[str, Any]:
    """Set only the no_usb flag in meta.yaml, preserving unknown keys and refreshing the index."""
    with ENTRY_LOCK:
        folder = _entry_folder(archive_root, relative_path)
        _read_existing(folder)
        try:
            update_meta(folder, {"no_usb": bool(no_usb)})
        except SidecarError as exc:
            raise EntryValidationError(f"could not write meta.yaml: {exc}") from exc
        if not scanner.index_entry(archive_root, folder, location):
            log.warning("updated %s no_usb flag but index update failed", folder)
        return _load_folder(archive_root, relative_path, folder, location)


def _ensure_target_parents(target_root: Path, relative_parent: Path) -> list[Path]:
    if not str(relative_parent) or str(relative_parent) == ".":
        return []
    created: list[Path] = []
    current = target_root
    for part in relative_parent.parts:
        current = current / part
        if os.path.lexists(current):
            try:
                info = current.lstat()
            except OSError as exc:
                raise EntryValidationError("target folder path is not accessible") from exc
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                raise EntryValidationError("target folder path is not a folder")
            continue
        try:
            current.mkdir()
        except OSError as exc:
            raise EntryValidationError(f"could not create target folder: {exc}") from exc
        created.append(current)
    return created


def _remove_created_dirs(created: list[Path]) -> None:
    for folder in reversed(created):
        try:
            folder.rmdir()
        except OSError:
            pass


def move_entry(
    settings: Settings,
    location: str,
    relative_path: str,
    target_location: str,
) -> dict[str, Any]:
    """Move one entry folder between archive locations without overwriting anything."""
    try:
        source_location = require_location(settings, location)
        clean_target = require_location(settings, target_location)
    except LocationError as exc:
        raise EntryValidationError(str(exc)) from exc
    if source_location == clean_target:
        raise EntryValidationError("source and target location must differ")
    source_root = root_for(settings, source_location)
    target_root = root_for(settings, clean_target)
    if not source_root.is_dir():
        raise EntryNotFound("source archive location is not available")
    if not target_root.is_dir():
        raise EntryValidationError("target archive location is not available")
    with ENTRY_LOCK:
        folder = _entry_folder(source_root, relative_path)
        _read_existing(folder)
        relative = folder.relative_to(source_root)
        target_dir = target_root / relative
        if os.path.lexists(target_dir):
            raise EntryValidationError(
                f"target already exists: {relative.as_posix()}"
            )
        created = _ensure_target_parents(target_root, relative.parent)
        try:
            os.rename(folder, target_dir)
        except OSError as exc:
            _remove_created_dirs(created)
            if exc.errno == errno.EXDEV:
                raise EntryValidationError(
                    "could not move entry: source and target locations are on different filesystems"
                ) from exc
            raise EntryValidationError(f"could not move entry: {exc}") from exc
        if not scanner.remove_entry(relative.as_posix(), source_location):
            log.warning("moved %s but old index row removal failed", folder)
        if not scanner.index_entry(target_root, target_dir, clean_target):
            log.warning("moved %s but index update failed", target_dir)
        try:
            with session_scope() as conn:
                conn.execute(
                    "UPDATE jobs SET category_location = ? "
                    "WHERE category_location = ? AND category_path = ?",
                    (clean_target, source_location, relative.as_posix()),
                )
        except Exception as exc:  # noqa: BLE001
            log.warning("could not update job links after moving %s: %s", relative, exc)
        return _load_folder(
            target_root, relative.as_posix(), target_dir, clean_target
        )


def _merge_device_spellings_in_root(
    archive_root: Path,
    location: str,
    clean_target: str,
    target_key: str,
    result: dict[str, Any],
    include_location: bool = False,
) -> None:
    def location_fields() -> dict[str, str]:
        return {"location": location} if include_location else {}

    for folder in scanner.iter_entry_dirs(archive_root):
        try:
            relative = folder.relative_to(archive_root).as_posix()
        except ValueError:
            continue
        try:
            meta = read_meta(folder)
        except SidecarError as exc:
            result["failed"].append(
                {"path": relative, **location_fields(), "error": str(exc)}
            )
            continue
        if meta is None:
            continue
        current = _text(meta.get("target_device")).strip()
        if (
            not current
            or current == clean_target
            or search.device_key(current) != target_key
        ):
            continue
        fields = {"target_device": clean_target}
        try:
            if (
                _text(meta.get("kind")) == "device_installation"
                and relative.startswith("12_Device_Installations/")
            ):
                try:
                    segment = validate_segment(clean_target, "target device")
                except ValueError as exc:
                    raise EntryValidationError(str(exc)) from exc
                parts = Path(relative).parts
                if len(parts) < 3:
                    raise EntryValidationError(
                        "entry move requires a <group>/<folder>/<entry> path"
                    )
                if parts[1].casefold() != segment.casefold():
                    moved_rel, _target_dir = _move_entry(
                        archive_root,
                        folder,
                        Path(relative),
                        segment,
                        fields,
                        location,
                    )
                    new_path = moved_rel.as_posix()
                else:
                    try:
                        update_meta(folder, fields)
                    except SidecarError as exc:
                        raise EntryValidationError(str(exc)) from exc
                    if not scanner.index_entry(archive_root, folder, location):
                        log.warning("updated %s but index update failed", folder)
                    new_path = relative
            else:
                try:
                    update_meta(folder, fields)
                except SidecarError as exc:
                    raise EntryValidationError(str(exc)) from exc
                if not scanner.index_entry(archive_root, folder, location):
                    log.warning("updated %s but index update failed", folder)
                new_path = relative
        except EntryValidationError as exc:
            result["failed"].append(
                {"path": relative, **location_fields(), "error": str(exc)}
            )
            continue
        result["applied"].append(
            {
                "path": new_path,
                "previous_path": relative,
                **location_fields(),
                "previous_device": current,
                "device": clean_target,
            }
        )


def merge_target_device_spellings(
    archive_root: Path | Settings, target_device: str
) -> dict[str, Any]:
    """Rewrite entries whose target_device normalizes to target_device to its spelling."""
    clean_target = _validate_optional(target_device, "target device", MAX_DEVICE_LENGTH)
    target_key = search.device_key(clean_target or "")
    if clean_target is None or not target_key:
        raise EntryValidationError("invalid target device")
    include_location = isinstance(archive_root, Settings) and (
        archive_root.cloud_root is not None
    )
    if isinstance(archive_root, Settings):
        roots = [
            (item.id, item.root)
            for item in configured_locations(archive_root)
            if item.root.is_dir()
        ]
        if not roots:
            raise EntryValidationError("archive root is not available")
    else:
        if not archive_root.is_dir():
            raise EntryValidationError("archive root is not available")
        roots = [(LOCAL, archive_root)]
    result: dict[str, Any] = {
        "target": clean_target,
        "applied": [],
        "failed": [],
    }
    with ENTRY_LOCK:
        for location, root in roots:
            _merge_device_spellings_in_root(
                root,
                location,
                clean_target,
                target_key,
                result,
                include_location=include_location,
            )
    return result
