# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Read-only browsing of entry folder contents and playable media resolution."""
from __future__ import annotations

import logging
import os
import stat
from pathlib import Path
from typing import Any

from .paths import safe_child

log = logging.getLogger(__name__)
CONTENTS_LIMIT = 100
MAX_CONTENTS_LIMIT = 200
HIDDEN_CONTENT_NAMES = frozenset({"meta.yaml", ".DS_Store", "@eaDir", "#recycle"})

MEDIA_TYPES: dict[str, tuple[str, str]] = {
    ".mp3": ("audio/mpeg", "audio"),
    ".ogg": ("audio/ogg", "audio"),
    ".oga": ("audio/ogg", "audio"),
    ".opus": ("audio/ogg", "audio"),
    ".wav": ("audio/wav", "audio"),
    ".flac": ("audio/flac", "audio"),
    ".m4a": ("audio/mp4", "audio"),
    ".aac": ("audio/aac", "audio"),
    ".mp4": ("video/mp4", "video"),
    ".m4v": ("video/mp4", "video"),
    ".webm": ("video/webm", "video"),
    ".ogv": ("video/ogg", "video"),
    ".mov": ("video/quicktime", "video"),
    ".mkv": ("video/x-matroska", "video"),
}


class ContentsError(RuntimeError):
    """Base error for entry contents browsing and media resolution."""


class ContentsNotFound(ContentsError):
    """The entry, folder or file does not exist."""


class ContentsValidationError(ContentsError):
    """The requested path is unsafe or not supported."""


class ContentsUnsupported(ContentsError):
    """The selected file is not an allowed inline media type."""


def _bounded_int(
    value: object, default: int, minimum: int, maximum: int | None = None
) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    number = max(number, minimum)
    if maximum is not None:
        number = min(number, maximum)
    return number


def _entry_folder(archive_root: Path, relative_path: str) -> Path:
    from .entries import EntryNotFound, EntryValidationError, _entry_folder as resolve

    try:
        return resolve(archive_root, relative_path)
    except EntryNotFound as exc:
        raise ContentsNotFound(str(exc)) from exc
    except EntryValidationError as exc:
        raise ContentsValidationError(str(exc)) from exc


def _resolve_subdir(entry_folder: Path, subdir: str) -> Path:
    if subdir in ("", "."):
        return entry_folder
    try:
        target = safe_child(entry_folder, subdir, allow_hidden=True)
    except ValueError as exc:
        raise ContentsValidationError("invalid folder path") from exc
    current = entry_folder
    for part in target.relative_to(entry_folder).parts:
        if part in HIDDEN_CONTENT_NAMES:
            raise ContentsValidationError("invalid folder path")
        current = current / part
        try:
            info = current.lstat()
        except OSError as exc:
            raise ContentsNotFound("folder not found") from exc
        if stat.S_ISLNK(info.st_mode):
            raise ContentsValidationError("symlinked folders are not supported")
        if not stat.S_ISDIR(info.st_mode):
            raise ContentsNotFound("folder not found")
    return target


def media_info(name: str) -> tuple[str, str] | None:
    """Return (mime_type, media_kind) for an allowlisted audio/video filename."""
    return MEDIA_TYPES.get(Path(name).suffix.casefold())


def list_folder(
    archive_root: Path,
    entry_path: str,
    *,
    subdir: str = "",
    limit: int = CONTENTS_LIMIT,
    offset: int = 0,
) -> dict[str, Any]:
    """List direct children of one entry folder (or a subfolder inside it)."""
    limit = _bounded_int(limit, CONTENTS_LIMIT, 1, MAX_CONTENTS_LIMIT)
    offset = _bounded_int(offset, 0, 0)
    folder = _entry_folder(archive_root, entry_path)
    current = _resolve_subdir(folder, subdir)
    try:
        with os.scandir(current) as iterator:
            raw_items = list(iterator)
    except OSError as exc:
        log.warning("could not list entry folder %s: %s", current, exc)
        raise ContentsError("folder contents could not be read") from exc

    items: list[dict[str, Any]] = []
    relative_parts = current.relative_to(folder).parts
    for raw in raw_items:
        name = raw.name
        if name in HIDDEN_CONTENT_NAMES:
            continue
        try:
            info = raw.stat(follow_symlinks=False)
        except OSError as exc:
            log.warning("could not inspect %s: %s", raw.path, exc)
            continue
        if stat.S_ISLNK(info.st_mode):
            continue
        if stat.S_ISDIR(info.st_mode):
            is_dir = True
            size = 0
            mime = ""
            kind = ""
        elif stat.S_ISREG(info.st_mode):
            is_dir = False
            size = max(int(info.st_size), 0)
            media = media_info(name)
            mime = media[0] if media else ""
            kind = media[1] if media else ""
        else:
            continue
        items.append(
            {
                "name": name,
                "is_dir": is_dir,
                "size_bytes": size,
                "media_type": mime,
                "media_kind": kind,
                "relative_path": "/".join((*relative_parts, name)),
            }
        )
    items.sort(key=lambda item: (not item["is_dir"], item["name"].casefold(), item["name"]))
    breadcrumbs: list[dict[str, str]] = []
    accumulated: list[str] = []
    for part in relative_parts:
        accumulated.append(part)
        breadcrumbs.append({"name": part, "path": "/".join(accumulated)})
    return {
        "folder_name": folder.name,
        "subdir": "/".join(relative_parts),
        "breadcrumbs": breadcrumbs,
        "items": items[offset : offset + limit],
        "total": len(items),
        "limit": limit,
        "offset": offset,
    }


def resolve_media_file(
    archive_root: Path, entry_path: str, relative_file: str
) -> tuple[Path, str, str, str]:
    """Resolve one allowlisted media file inside an entry without following symlinks."""
    folder = _entry_folder(archive_root, entry_path)
    if not isinstance(relative_file, str) or not relative_file:
        raise ContentsValidationError("invalid file path")
    try:
        target = safe_child(folder, relative_file, allow_hidden=True)
    except ValueError as exc:
        raise ContentsValidationError("invalid file path") from exc
    current = folder
    for part in target.relative_to(folder).parts:
        if part in HIDDEN_CONTENT_NAMES:
            raise ContentsValidationError("invalid file path")
        current = current / part
        try:
            info = current.lstat()
        except OSError as exc:
            raise ContentsNotFound("file not found") from exc
        if stat.S_ISLNK(info.st_mode):
            raise ContentsValidationError("symlinked files are not supported")
    try:
        info = current.lstat()
    except OSError as exc:
        raise ContentsNotFound("file not found") from exc
    if not stat.S_ISREG(info.st_mode):
        raise ContentsNotFound("file not found")
    if current.name in HIDDEN_CONTENT_NAMES:
        raise ContentsValidationError("invalid file path")
    media = media_info(current.name)
    if media is None:
        raise ContentsUnsupported("unsupported media type")
    relative = current.relative_to(folder).as_posix()
    return current, media[0], media[1], relative
