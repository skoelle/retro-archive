# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Read-only browsing of entry folder contents and playable media resolution."""
from __future__ import annotations

import asyncio
import logging
import os
import stat
from collections import OrderedDict
from pathlib import Path
from typing import Any

from .paths import safe_child

log = logging.getLogger(__name__)
CONTENTS_LIMIT = 100
MAX_CONTENTS_LIMIT = 200
CONTENTS_SCAN_TIMEOUT = 2.0
CONTENTS_CACHE_MAX_FOLDERS = 32
CONTENTS_QUERY_MAX_LENGTH = 200
CONTENTS_SORTS = ("name", "name_desc")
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


class ContentsPending(ContentsError):
    """A large folder listing is still being scanned in the background."""


def normalize_query(value: object) -> str:
    """Normalize the folder-name filter to a bounded stripped string."""
    text = value.strip() if isinstance(value, str) else ""
    return text[:CONTENTS_QUERY_MAX_LENGTH]


def normalize_sort(value: object) -> str:
    """Return a supported contents sort mode, falling back to name ascending."""
    text = value.strip().lower() if isinstance(value, str) else ""
    return text if text in CONTENTS_SORTS else "name"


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


def _scan_entries(folder: Path) -> tuple[tuple[str, bool], ...]:
    """Collect hidden-filtered (name, is_dir) pairs without stat-ing file sizes."""
    entries: list[tuple[str, bool]] = []
    try:
        with os.scandir(folder) as iterator:
            for raw in iterator:
                name = raw.name
                if name in HIDDEN_CONTENT_NAMES:
                    continue
                try:
                    if raw.is_symlink():
                        continue
                    if raw.is_dir(follow_symlinks=False):
                        is_dir = True
                    elif raw.is_file(follow_symlinks=False):
                        is_dir = False
                    else:
                        continue
                except OSError as exc:
                    log.warning("could not inspect %s: %s", raw.path, exc)
                    continue
                entries.append((name, is_dir))
    except OSError as exc:
        log.warning("could not list entry folder %s: %s", folder, exc)
        raise ContentsError("folder contents could not be read") from exc
    entries.sort(key=lambda item: (not item[1], item[0].casefold(), item[0]))
    return tuple(entries)


def _filter_and_sort_entries(
    entries: tuple[tuple[str, bool], ...],
    query: str,
    sort: str,
) -> tuple[tuple[str, bool], ...]:
    if query:
        needle = query.casefold()
        selected = tuple(item for item in entries if needle in item[0].casefold())
    else:
        selected = entries
    if sort != "name_desc":
        return selected
    directories = sorted(
        (item for item in selected if item[1]),
        key=lambda item: (item[0].casefold(), item[0]),
        reverse=True,
    )
    files = sorted(
        (item for item in selected if not item[1]),
        key=lambda item: (item[0].casefold(), item[0]),
        reverse=True,
    )
    return tuple((*directories, *files))


def _build_page(
    folder: Path,
    current: Path,
    entries: tuple[tuple[str, bool], ...],
    limit: int,
    offset: int,
    *,
    query: str = "",
    sort: str = "name",
) -> dict[str, Any]:
    """Build one page; only selected page entries are stat-ed for sizes."""
    query = normalize_query(query)
    sort = normalize_sort(sort)
    filtered = _filter_and_sort_entries(entries, query, sort)
    items: list[dict[str, Any]] = []
    relative_parts = current.relative_to(folder).parts
    for name, is_dir in filtered[offset : offset + limit]:
        if is_dir:
            size = 0
            mime = ""
            kind = ""
        else:
            path = current / name
            try:
                info = path.lstat()
            except OSError as exc:
                log.warning("could not inspect %s: %s", path, exc)
                continue
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                continue
            size = max(int(info.st_size), 0)
            media = media_info(name)
            mime = media[0] if media else ""
            kind = media[1] if media else ""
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
    breadcrumbs: list[dict[str, str]] = []
    accumulated: list[str] = []
    for part in relative_parts:
        accumulated.append(part)
        breadcrumbs.append({"name": part, "path": "/".join(accumulated)})
    return {
        "folder_name": folder.name,
        "subdir": "/".join(relative_parts),
        "breadcrumbs": breadcrumbs,
        "items": items,
        "total": len(filtered),
        "folder_total": len(entries),
        "q": query,
        "sort": sort,
        "limit": limit,
        "offset": offset,
    }


def _directory_signature(folder: Path) -> tuple[int, int, int]:
    try:
        info = folder.lstat()
    except OSError as exc:
        raise ContentsNotFound("folder not found") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise ContentsNotFound("folder not found")
    return (int(info.st_ino), int(info.st_mtime_ns), int(info.st_size))


def list_folder(
    archive_root: Path,
    entry_path: str,
    *,
    subdir: str = "",
    limit: int = CONTENTS_LIMIT,
    offset: int = 0,
    q: str = "",
    sort: str = "name",
) -> dict[str, Any]:
    """List direct children of one entry folder (or a subfolder inside it)."""
    limit = _bounded_int(limit, CONTENTS_LIMIT, 1, MAX_CONTENTS_LIMIT)
    offset = _bounded_int(offset, 0, 0)
    folder = _entry_folder(archive_root, entry_path)
    current = _resolve_subdir(folder, subdir)
    entries = _scan_entries(current)
    return _build_page(
        folder, current, entries, limit, offset, query=q, sort=sort
    )


class FolderContentsCache:
    """Disposable in-memory listing cache with background scans and a short wait."""

    def __init__(
        self,
        *,
        scan_timeout: float = CONTENTS_SCAN_TIMEOUT,
        max_folders: int = CONTENTS_CACHE_MAX_FOLDERS,
    ) -> None:
        self.scan_timeout = max(float(scan_timeout), 0.0)
        self.max_folders = max(int(max_folders), 1)
        self._cache: OrderedDict[
            str, tuple[tuple[int, int, int], tuple[tuple[str, bool], ...]]
        ] = OrderedDict()
        self._pending: dict[
            str, tuple[tuple[int, int, int], asyncio.Task[tuple[tuple[str, bool], ...]]]
        ] = {}

    @staticmethod
    def _consume_task_result(task: asyncio.Task[tuple[tuple[str, bool], ...]]) -> None:
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            log.warning("background folder contents scan failed: %s", exc)

    def _store(
        self,
        key: str,
        signature: tuple[int, int, int],
        entries: tuple[tuple[str, bool], ...],
    ) -> None:
        self._cache[key] = (signature, entries)
        self._cache.move_to_end(key)
        while len(self._cache) > self.max_folders:
            self._cache.popitem(last=False)

    async def _scan_and_store(
        self,
        key: str,
        current: Path,
        signature: tuple[int, int, int],
    ) -> tuple[tuple[str, bool], ...]:
        try:
            entries = await asyncio.to_thread(_scan_entries, current)
        except ContentsError:
            if self._pending.get(key, (None, None))[0] == signature:
                self._pending.pop(key, None)
            raise
        except Exception as exc:  # noqa: BLE001
            if self._pending.get(key, (None, None))[0] == signature:
                self._pending.pop(key, None)
            raise ContentsError("folder contents could not be read") from exc
        if self._pending.get(key, (None, None))[0] == signature:
            self._pending.pop(key, None)
        self._store(key, signature, entries)
        return entries

    async def list_folder(
        self,
        archive_root: Path,
        entry_path: str,
        *,
        subdir: str = "",
        limit: int = CONTENTS_LIMIT,
        offset: int = 0,
        q: str = "",
        sort: str = "name",
    ) -> dict[str, Any]:
        limit = _bounded_int(limit, CONTENTS_LIMIT, 1, MAX_CONTENTS_LIMIT)
        offset = _bounded_int(offset, 0, 0)
        folder = _entry_folder(archive_root, entry_path)
        current = _resolve_subdir(folder, subdir)
        signature = _directory_signature(current)
        key = str(current)
        cached = self._cache.get(key)
        if cached is not None and cached[0] == signature:
            self._cache.move_to_end(key)
            return _build_page(
                folder, current, cached[1], limit, offset, query=q, sort=sort
            )
        pending = self._pending.get(key)
        if pending is not None and pending[0] == signature:
            task = pending[1]
        else:
            task = asyncio.create_task(self._scan_and_store(key, current, signature))
            task.add_done_callback(self._consume_task_result)
            self._pending[key] = (signature, task)
        try:
            entries = await asyncio.wait_for(
                asyncio.shield(task), timeout=self.scan_timeout
            )
        except TimeoutError as exc:
            raise ContentsPending(
                "Contents listing is being prepared for this large folder; try again shortly."
            ) from exc
        except asyncio.CancelledError:
            raise
        except ContentsError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ContentsError("folder contents could not be read") from exc
        return _build_page(
            folder, current, entries, limit, offset, query=q, sort=sort
        )

    async def aclose(self) -> None:
        tasks = [task for _, task in self._pending.values() if not task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._pending.clear()
        self._cache.clear()


def resolve_file(
    archive_root: Path, entry_path: str, relative_file: str
) -> tuple[Path, str, str, str]:
    """Resolve one regular file inside an entry without following symlinks."""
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
    mime = media[0] if media else ""
    kind = media[1] if media else ""
    relative = current.relative_to(folder).as_posix()
    return current, mime, kind, relative


def resolve_media_file(
    archive_root: Path, entry_path: str, relative_file: str
) -> tuple[Path, str, str, str]:
    """Resolve one allowlisted media file inside an entry without following symlinks."""
    path, mime, kind, relative = resolve_file(archive_root, entry_path, relative_file)
    if not kind:
        raise ContentsUnsupported("unsupported media type")
    return path, mime, kind, relative
