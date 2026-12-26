# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Rebuilds the SQLite index by scanning the archive tree."""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from . import guides
from .db import session_scope
from .paths import is_ignored
from .sidecar import META_NAME, SidecarError, read_meta

log = logging.getLogger(__name__)


def iter_entry_dirs(archive_root: Path) -> Iterator[Path]:
    """Yield folders containing meta.yaml without descending into entries or ignored trees."""
    if not archive_root.is_dir():
        log.warning("archive root %s does not exist", archive_root)
        return
    stack = [archive_root]
    while stack:
        folder = stack.pop()
        try:
            with os.scandir(folder) as iterator:
                items = [(entry.name, entry.path) for entry in iterator]
        except OSError as exc:
            log.warning("cannot list %s: %s", folder, exc)
            continue
        for name, raw_path in sorted(items):
            if is_ignored(name):
                continue
            child = Path(raw_path)
            try:
                mode = child.lstat().st_mode
            except OSError as exc:
                log.warning("cannot inspect %s: %s", child, exc)
                continue
            if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
                continue
            meta = child / META_NAME
            try:
                if meta.is_symlink():
                    log.warning("ignoring symlinked meta.yaml in %s", child)
                    continue
                if meta.is_file():
                    yield child
                    continue
            except OSError as exc:
                log.warning("cannot inspect %s: %s", meta, exc)
                continue
            stack.append(child)


def _text(value: Any) -> str:
    return "" if value is None else value if isinstance(value, str) else str(value)


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = _text(value)
    return text or None


def _to_int(value: Any) -> int:
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return 0


def parse_entry(
    archive_root: Path,
    entry_dir: Path,
    issues: list[dict[str, str]] | None = None,
) -> dict[str, Any] | None:
    """Build an index row from one entry folder, or None when its meta.yaml is unusable."""
    relative: Path | None = None
    try:
        relative = entry_dir.relative_to(archive_root)
        meta = read_meta(entry_dir)
    except (ValueError, SidecarError) as exc:
        log.warning("skipping %s: %s", entry_dir, exc)
        if issues is not None:
            issues.append(
                {
                    "path": relative.as_posix() if relative is not None else str(entry_dir),
                    "error": str(exc),
                }
            )
        return None
    if meta is None:
        log.warning("skipping %s: meta.yaml disappeared", entry_dir)
        if issues is not None:
            issues.append(
                {"path": relative.as_posix(), "error": "meta.yaml disappeared"}
            )
        return None
    folder_name = entry_dir.name
    title = _text(meta.get("title")).strip() or folder_name
    raw_tags = meta.get("tags")
    tags = [tag for tag in raw_tags if isinstance(tag, str)] if isinstance(raw_tags, list) else []
    source = meta.get("source") if isinstance(meta.get("source"), dict) else {}
    return {
        "path": relative.as_posix(),
        "folder_name": folder_name,
        "title": title,
        "kind": _text(meta.get("kind")),
        "platform": _text(meta.get("platform")),
        "target_device": _optional_text(meta.get("target_device")),
        "packaging": _text(meta.get("packaging")),
        "needs_extract": meta.get("needs_extract") is True,
        "size_bytes": _to_int(meta.get("size_bytes")),
        "source_url": _optional_text(source.get("url")),
        "source_added": _optional_text(source.get("added")),
        "tags": tags,
        "usb": meta.get("usb") is True,
        "has_guide": guides.has_guide(entry_dir, meta),
        "duplicate_of": _optional_text(meta.get("duplicate_of")),
        "notes": _text(meta.get("notes")),
    }


def _insert_entry(conn: sqlite3.Connection, row: dict[str, Any]) -> int:
    cur = conn.execute(
        "INSERT INTO entries (path, folder_name, title, kind, platform, target_device, "
        "packaging, needs_extract, size_bytes, source_url, source_added, tags, usb, "
        "has_guide, duplicate_of, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            row["path"],
            row["folder_name"],
            row["title"],
            row["kind"],
            row["platform"],
            row["target_device"],
            row["packaging"],
            int(bool(row["needs_extract"])),
            row["size_bytes"],
            row["source_url"],
            row["source_added"],
            json.dumps(row["tags"], ensure_ascii=False),
            int(bool(row["usb"])),
            int(bool(row["has_guide"])),
            row["duplicate_of"],
            row["notes"],
        ),
    )
    entry_id = cur.lastrowid
    conn.execute(
        "INSERT INTO entries_fts (rowid, title, platform, kind, tags, notes, folder_name, "
        "target_device) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            entry_id,
            row["title"],
            row["platform"],
            row["kind"],
            " ".join(row["tags"]),
            row["notes"],
            row["folder_name"],
            row["target_device"] or "",
        ),
    )
    return int(entry_id)


def _archive_root_available(archive_root: Path) -> bool:
    if not archive_root.is_dir():
        log.warning("archive root %s is missing or not a directory, keeping index", archive_root)
        return False
    try:
        with os.scandir(archive_root):
            pass
    except OSError as exc:
        log.warning("archive root %s is not readable, keeping index: %s", archive_root, exc)
        return False
    return True


def rebuild_index(
    archive_root: Path, issues: list[dict[str, str]] | None = None
) -> int | None:
    """Rebuild the index from meta.yaml files; None when the archive root is unavailable."""
    if not _archive_root_available(archive_root):
        return None
    rows: list[dict[str, Any]] = []
    try:
        for entry_dir in iter_entry_dirs(archive_root):
            row = parse_entry(archive_root, entry_dir, issues=issues)
            if row is not None:
                rows.append(row)
    except Exception as exc:  # noqa: BLE001
        log.exception("archive scan failed: %s", exc)
        return 0
    try:
        with session_scope() as conn:
            conn.execute("DELETE FROM entries_fts")
            conn.execute("DELETE FROM entries")
            for row in rows:
                _insert_entry(conn, row)
    except Exception as exc:  # noqa: BLE001
        log.exception("index rebuild failed: %s", exc)
        return 0
    log.info("indexed %d archive entries", len(rows))
    return len(rows)


def remove_entry(relative_path: str) -> bool:
    """Remove one entry and its FTS row by relative path. Never raises."""
    try:
        with session_scope() as conn:
            existing = conn.execute(
                "SELECT id FROM entries WHERE path = ?", (relative_path,)
            ).fetchone()
            if existing is None:
                return True
            conn.execute("DELETE FROM entries_fts WHERE rowid = ?", (existing["id"],))
            conn.execute("DELETE FROM entries WHERE id = ?", (existing["id"],))
    except Exception as exc:  # noqa: BLE001
        log.exception("could not remove %s from index: %s", relative_path, exc)
        return False
    return True


def index_entry(archive_root: Path, entry_dir: Path) -> bool:
    """Insert or update a single entry in the index. Never raises."""
    row = parse_entry(archive_root, entry_dir)
    if row is None:
        return False
    try:
        with session_scope() as conn:
            existing = conn.execute(
                "SELECT id FROM entries WHERE path = ?", (row["path"],)
            ).fetchone()
            if existing is not None:
                conn.execute("DELETE FROM entries_fts WHERE rowid = ?", (existing["id"],))
                conn.execute("DELETE FROM entries WHERE id = ?", (existing["id"],))
            _insert_entry(conn, row)
    except Exception as exc:  # noqa: BLE001
        log.exception("could not index %s: %s", entry_dir, exc)
        return False
    return True
