# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Job status constants and row serialization for the SQLite index."""
from __future__ import annotations

import json
import sqlite3
from typing import Any

JOB_STATUSES = ("queued", "running", "done", "failed", "cancelled")
ACTIVE_JOB_STATUSES = ("queued", "running")
DUPLICATE_JOB_STATUSES = ("queued", "running", "done")

ENTRY_KINDS = (
    "collection",
    "game",
    "roms",
    "device_image",
    "emulator",
    "magazine",
    "metadata",
    "tool",
    "other",
)
TAXONOMY_GROUPS = (
    "01_Collections",
    "02_Games",
    "04_RomsDirs",
    "07_Metadata",
    "11_Device_Images",
    "81_Misc_Emulators",
)
PACKAGING_VALUES = ("folder", "archive", "image", "file")

ENTRY_COLUMNS = (
    "id",
    "path",
    "folder_name",
    "title",
    "kind",
    "platform",
    "target_device",
    "packaging",
    "needs_extract",
    "size_bytes",
    "source_url",
    "source_added",
    "tags",
    "usb",
    "duplicate_of",
    "notes",
)

JOB_COLUMNS = (
    "id",
    "url",
    "title",
    "note",
    "status",
    "gid",
    "total_bytes",
    "completed_bytes",
    "error",
    "created_at",
    "started_at",
    "finished_at",
    "files",
)


def job_to_dict(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    """Convert a jobs row into the API/UI dictionary."""
    data = {name: row[name] for name in JOB_COLUMNS if name != "files"}
    raw = row["files"] if "files" in row.keys() else "[]"
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        parsed = []
    if not isinstance(parsed, list):
        parsed = []
    data["files"] = [item for item in parsed if isinstance(item, str)]
    return data


def entry_to_dict(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    """Convert an entries row into the API/UI dictionary."""
    data = {name: row[name] for name in ENTRY_COLUMNS if name not in ("tags", "needs_extract", "usb")}
    raw_tags = row["tags"] if "tags" in row.keys() else "[]"
    try:
        parsed = json.loads(raw_tags) if isinstance(raw_tags, str) else raw_tags
    except (TypeError, ValueError):
        parsed = []
    if not isinstance(parsed, list):
        parsed = []
    data["tags"] = [item for item in parsed if isinstance(item, str)]
    data["needs_extract"] = bool(row["needs_extract"]) if "needs_extract" in row.keys() else False
    data["usb"] = bool(row["usb"]) if "usb" in row.keys() else False
    return data
