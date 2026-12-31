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
    "device_pack",
    "device_installation",
    "emulator",
    "magazine",
    "metadata",
    "book",
    "documentation",
    "tool",
    "model",
    "music",
    "video",
    "podcast",
    "photos",
    "savegame",
    "other",
)
TAXONOMY_GROUPS = (
    "01_Collections",
    "02_Games",
    "04_RomsDirs",
    "07_Metadata",
    "11_Device_Images",
    "12_Device_Installations",
    "13_Device_Packs",
    "51_BBS",
    "52_Sound",
    "53_Graphics",
    "54_Documentation",
    "55_Cheats",
    "56_Retro_Literature",
    "57_Novels",
    "58_Tools",
    "59_Sourcecode",
    "81_Misc_Emulators",
    "82_System_Software",
    "83_Tools_PC_Games",
    "84_PC_Savegames",
    "85_PC_Mods",
    "86_3D_Print",
    "91_media",
    "92_Event_Photos",
    "93_Retro_Toys",
    "94_Retro_Series",
)
DIRECT_TAXONOMY_GROUPS = (
    "83_Tools_PC_Games",
    "85_PC_Mods",
    "86_3D_Print",
    "93_Retro_Toys",
    "94_Retro_Series",
)
PACKAGING_VALUES = ("folder", "archive", "image", "file")

ENTRY_COLUMNS = (
    "id",
    "location",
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
    "no_usb",
    "has_guide",
    "duplicate_of",
    "notes",
)

JOB_COLUMNS = (
    "id",
    "url",
    "title",
    "note",
    "guide_url",
    "status",
    "gid",
    "total_bytes",
    "completed_bytes",
    "error",
    "created_at",
    "started_at",
    "finished_at",
    "files",
    "category_group",
    "category_platform",
    "category_kind",
    "category_target_device",
    "category_location",
    "category_status",
    "category_path",
    "category_error",
    "items",
    "hidden_at",
)

_JOB_CATEGORY_FIELDS = (
    ("category_group", "group"),
    ("category_platform", "platform"),
    ("category_kind", "kind"),
    ("category_target_device", "target_device"),
    ("category_location", "category_location"),
    ("category_status", "category_status"),
    ("category_path", "category_path"),
    ("category_error", "category_error"),
)
_JOB_DATA_COLUMNS = tuple(
    name
    for name in JOB_COLUMNS
    if name not in {"files", "items", *(db for db, _ in _JOB_CATEGORY_FIELDS)}
)


def _parse_json_list(raw: Any) -> list[Any]:
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def _to_non_negative_int(value: Any) -> int:
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return 0


def _clean_job_item(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    url = item.get("url")
    if not isinstance(url, str) or not url:
        return None
    files = item.get("files")
    return {
        "url": url,
        "gid": item.get("gid") if isinstance(item.get("gid"), str) and item.get("gid") else None,
        "status": str(item.get("status") or "queued"),
        "total_bytes": _to_non_negative_int(item.get("total_bytes")),
        "completed_bytes": _to_non_negative_int(item.get("completed_bytes")),
        "download_speed": _to_non_negative_int(item.get("download_speed")),
        "error": item.get("error") if isinstance(item.get("error"), str) else None,
        "files": [entry for entry in files if isinstance(entry, str)]
        if isinstance(files, list)
        else [],
    }


def decode_job_items(row: sqlite3.Row | dict[str, Any]) -> list[dict[str, Any]]:
    """Return normalized per-URL item states, falling back to legacy job columns."""
    keys = row.keys() if hasattr(row, "keys") else ()
    raw = row["items"] if "items" in keys else "[]"
    parsed = _parse_json_list(raw)
    items = [cleaned for item in parsed if (cleaned := _clean_job_item(item)) is not None]
    if items:
        return items
    url = row["url"] if "url" in keys else ""
    if not isinstance(url, str) or not url:
        return []
    files = row["files"] if "files" in keys else []
    return [
        {
            "url": url,
            "gid": row["gid"] if "gid" in keys else None,
            "status": str(row["status"] or "queued") if "status" in keys else "queued",
            "total_bytes": _to_non_negative_int(row["total_bytes"])
            if "total_bytes" in keys
            else 0,
            "completed_bytes": _to_non_negative_int(row["completed_bytes"])
            if "completed_bytes" in keys
            else 0,
            "download_speed": 0,
            "error": row["error"] if "error" in keys else None,
            "files": [entry for entry in _parse_json_list(files) if isinstance(entry, str)],
        }
    ]


def job_to_dict(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    """Convert a jobs row into the API/UI dictionary."""
    data = {name: row[name] for name in _JOB_DATA_COLUMNS}
    raw = row["files"] if "files" in row.keys() else "[]"
    data["files"] = [item for item in _parse_json_list(raw) if isinstance(item, str)]
    items = decode_job_items(row)
    data["urls"] = [item["url"] for item in items]
    data["items"] = items
    keys = row.keys() if hasattr(row, "keys") else ()
    for db_name, output_name in _JOB_CATEGORY_FIELDS:
        data[output_name] = row[db_name] if db_name in keys else None
    return data


def entry_to_dict(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    """Convert an entries row into the API/UI dictionary."""
    data = {
        name: row[name]
        for name in ENTRY_COLUMNS
        if name not in ("tags", "needs_extract", "no_usb", "has_guide")
    }
    raw_tags = row["tags"] if "tags" in row.keys() else "[]"
    try:
        parsed = json.loads(raw_tags) if isinstance(raw_tags, str) else raw_tags
    except (TypeError, ValueError):
        parsed = []
    if not isinstance(parsed, list):
        parsed = []
    data["tags"] = [item for item in parsed if isinstance(item, str)]
    data["needs_extract"] = bool(row["needs_extract"]) if "needs_extract" in row.keys() else False
    data["no_usb"] = bool(row["no_usb"]) if "no_usb" in row.keys() else False
    data["has_guide"] = bool(row["has_guide"]) if "has_guide" in row.keys() else False
    return data
