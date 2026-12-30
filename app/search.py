# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""FTS5 search queries over the index."""
from __future__ import annotations

import logging
import re
import sqlite3
from typing import Any

from .db import session_scope
from .models import ENTRY_COLUMNS, entry_to_dict

log = logging.getLogger(__name__)
_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
_CONFLICT_PATHS_SUBQUERY = "SELECT path FROM entries GROUP BY path HAVING COUNT(DISTINCT location) > 1"
DEFAULT_LIMIT = 50
MAX_LIMIT = 200
OVER_15GB_BYTES = 15 * 1024**3


def build_fts_query(query: str) -> str | None:
    """Turn user input into a safe FTS5 AND query of prefix terms."""
    tokens = _TOKEN_RE.findall(query or "")
    if not tokens:
        return None
    return " AND ".join(f'"{token}"*' for token in tokens)


def _bounded_int(value: object, default: int, minimum: int, maximum: int | None = None) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    number = max(number, minimum)
    if maximum is not None:
        number = min(number, maximum)
    return number


def _normalize_location(value: object) -> str:
    text = value.strip().lower() if isinstance(value, str) else ""
    return text if text in ("local", "cloud") else ""


def _conflict_keys(conn: sqlite3.Connection) -> set[tuple[str, str]]:
    rows = conn.execute(
        f"SELECT location, path FROM entries WHERE path IN ({_CONFLICT_PATHS_SUBQUERY})"
    ).fetchall()
    return {(str(row["location"]), str(row["path"])) for row in rows}


def _quick_filter_conditions(
    no_guide: bool = False,
    conflict: bool = False,
    needs_extract: bool = False,
    missing_device: bool = False,
    over_15gb: bool = False,
) -> list[str]:
    """Return SQL conditions for the archive maintenance quick filters."""
    conditions: list[str] = []
    if no_guide:
        conditions.append("entries.has_guide = 0")
    if conflict:
        conditions.append(f"entries.path IN ({_CONFLICT_PATHS_SUBQUERY})")
    if needs_extract:
        conditions.append("entries.needs_extract = 1")
    if missing_device:
        conditions.append(
            "entries.kind IN ('device_image', 'device_installation') "
            "AND (entries.target_device IS NULL OR TRIM(entries.target_device) = '')"
        )
    if over_15gb:
        conditions.append(f"entries.size_bytes > {OVER_15GB_BYTES}")
    return conditions


def search_entries(
    query: str = "",
    platform: str = "",
    kind: str = "",
    device: str = "",
    no_usb: bool | None = None,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    location: str = "",
    no_guide: bool = False,
    conflict: bool = False,
    needs_extract: bool = False,
    missing_device: bool = False,
    over_15gb: bool = False,
) -> dict[str, Any]:
    """Search indexed entries. Returns {"total": int, "total_bytes": int, "items": [...]}."""
    limit = _bounded_int(limit, DEFAULT_LIMIT, 1, MAX_LIMIT)
    offset = _bounded_int(offset, 0, 0)
    platform = platform.strip() if isinstance(platform, str) else ""
    kind = kind.strip() if isinstance(kind, str) else ""
    device = device.strip() if isinstance(device, str) else ""
    location = _normalize_location(location)
    fts_query = build_fts_query(query if isinstance(query, str) else "")
    where: list[str] = []
    params: list[Any] = []
    if fts_query is not None:
        base = "FROM entries_fts JOIN entries ON entries.id = entries_fts.rowid"
        where.append("entries_fts MATCH ?")
        params.append(fts_query)
    else:
        base = "FROM entries"
    if platform:
        where.append("entries.platform = ?")
        params.append(platform)
    if kind:
        where.append("entries.kind = ?")
        params.append(kind)
    if device:
        where.append("entries.target_device = ?")
        params.append(device)
    if no_usb is not None:
        where.append("entries.no_usb = ?")
        params.append(1 if no_usb else 0)
    if location:
        where.append("entries.location = ?")
        params.append(location)
    where.extend(
        _quick_filter_conditions(
            no_guide=no_guide,
            conflict=conflict,
            needs_extract=needs_extract,
            missing_device=missing_device,
            over_15gb=over_15gb,
        )
    )
    where_sql = f" WHERE {' AND '.join(where)}" if where else ""
    columns = ", ".join(f"entries.{column}" for column in ENTRY_COLUMNS)
    if fts_query is not None:
        order = "bm25(entries_fts), entries.title COLLATE NOCASE, entries.path"
    else:
        order = "entries.title COLLATE NOCASE, entries.path, entries.location"
    try:
        with session_scope() as conn:
            totals = conn.execute(
                f"SELECT COUNT(*), COALESCE(SUM(entries.size_bytes), 0) {base}{where_sql}",
                params,
            ).fetchone()
            rows = conn.execute(
                f"SELECT {columns} {base}{where_sql} ORDER BY {order} LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            conflicts = _conflict_keys(conn)
    except sqlite3.Error as exc:
        log.warning("archive search failed: %s", exc)
        return {"total": 0, "total_bytes": 0, "items": []}
    items = []
    for row in rows:
        item = entry_to_dict(row)
        item["conflict"] = (item["location"], item["path"]) in conflicts
        items.append(item)
    return {"total": int(totals[0]), "total_bytes": int(totals[1]), "items": items}


def entry_neighbors(
    location: str, path: str
) -> dict[str, dict[str, str] | None]:
    """Return previous and next entries in the same group and platform."""
    clean_location = _normalize_location(location) or "local"
    try:
        with session_scope() as conn:
            row = conn.execute(
                "SELECT platform FROM entries WHERE location = ? AND path = ?",
                (clean_location, path),
            ).fetchone()
            if row is None:
                return {"previous": None, "next": None}
            group_name = path.split("/", 1)[0] if "/" in path else ""
            rows = conn.execute(
                f"SELECT location, path, title FROM entries "
                f"WHERE {_GROUP_EXPR} = ? AND platform = ? "
                "ORDER BY title COLLATE NOCASE, path, location",
                (group_name, row["platform"]),
            ).fetchall()
    except sqlite3.Error as exc:
        log.warning("could not list entry neighbors: %s", exc)
        return {"previous": None, "next": None}
    items = [
        {
            "location": str(item["location"]),
            "path": str(item["path"]),
            "title": str(item["title"]),
        }
        for item in rows
    ]
    current_index = next(
        (
            index
            for index, item in enumerate(items)
            if item["location"] == clean_location and item["path"] == path
        ),
        None,
    )
    if current_index is None:
        return {"previous": None, "next": None}
    previous = items[current_index - 1] if current_index > 0 else None
    following = items[current_index + 1] if current_index + 1 < len(items) else None
    return {"previous": previous, "next": following}


def count_entries(location: str = "") -> int | None:
    """Return the number of indexed entries, or None when the index is unavailable."""
    clean_location = _normalize_location(location)
    try:
        with session_scope() as conn:
            if clean_location:
                row = conn.execute(
                    "SELECT COUNT(*) FROM entries WHERE location = ?", (clean_location,)
                ).fetchone()
            else:
                row = conn.execute("SELECT COUNT(*) FROM entries").fetchone()
    except sqlite3.Error as exc:
        log.warning("could not count archive entries: %s", exc)
        return None
    return int(row[0]) if row is not None else 0


def has_conflict(location: str, path: str) -> bool:
    """True when the same relative entry path exists in another location."""
    try:
        with session_scope() as conn:
            row = conn.execute(
                "SELECT 1 FROM entries WHERE path = ? AND location != ? LIMIT 1",
                (path, location),
            ).fetchone()
    except sqlite3.Error as exc:
        log.warning("could not check entry conflict: %s", exc)
        return False
    return row is not None


def conflict_paths() -> list[dict[str, Any]]:
    """Return relative paths present in more than one location with their locations."""
    try:
        with session_scope() as conn:
            rows = conn.execute(
                f"SELECT location, path FROM entries WHERE path IN ({_CONFLICT_PATHS_SUBQUERY}) "
                "ORDER BY path, location"
            ).fetchall()
    except sqlite3.Error as exc:
        log.warning("could not list location conflicts: %s", exc)
        return []
    grouped: dict[str, list[str]] = {}
    for row in rows:
        grouped.setdefault(str(row["path"]), []).append(str(row["location"]))
    return [{"path": path, "locations": locations} for path, locations in grouped.items()]


def _distinct(column: str) -> list[str]:
    if column not in ("platform", "kind", "target_device"):
        raise ValueError("unsupported filter column")
    try:
        with session_scope() as conn:
            rows = conn.execute(
                f"SELECT DISTINCT {column} FROM entries WHERE {column} != '' "
                f"ORDER BY {column} COLLATE NOCASE"
            ).fetchall()
    except sqlite3.Error as exc:
        log.warning("could not list %s values: %s", column, exc)
        return []
    return [str(row[0]) for row in rows]


def canonical_platform(platform: str) -> str:
    """Reuse the existing spelling of a platform when it matches case-insensitively."""
    try:
        with session_scope() as conn:
            rows = conn.execute(
                "SELECT DISTINCT platform FROM entries WHERE platform != '' ORDER BY platform"
            ).fetchall()
    except Exception as exc:  # noqa: BLE001
        log.warning("could not load existing platforms: %s", exc)
        return platform
    folded = platform.casefold()
    for row in rows:
        existing = str(row["platform"])
        if existing.casefold() == folded:
            return existing
    return platform


def list_platforms() -> list[str]:
    """Return the platforms present in the index for filter selects."""
    return _distinct("platform")


def list_kinds() -> list[str]:
    """Return the kinds present in the index for filter selects."""
    return _distinct("kind")


def list_devices() -> list[str]:
    """Return the target devices present in the index for filter selects."""
    return _distinct("target_device")


def device_key(value: str) -> str:
    """Normalize a target device name for spelling comparisons."""
    return "".join(char for char in (value or "").casefold() if char.isalnum())


def canonical_target_device(device: str) -> str:
    """Reuse an existing target_device spelling under normalized name matching."""
    cleaned = (device or "").strip()
    if not cleaned:
        return cleaned
    key = device_key(cleaned)
    if key:
        for existing in list_devices():
            if device_key(existing) == key:
                return existing
    return cleaned


def list_device_counts() -> list[dict[str, Any]]:
    """Return indexed target devices with their entry counts."""
    try:
        with session_scope() as conn:
            rows = conn.execute(
                "SELECT target_device, COUNT(*) AS entry_count FROM entries "
                "WHERE target_device != '' "
                "GROUP BY target_device ORDER BY target_device COLLATE NOCASE"
            ).fetchall()
    except sqlite3.Error as exc:
        log.warning("could not list archive target devices: %s", exc)
        return []
    return [
        {
            "device": str(row["target_device"]),
            "entry_count": int(row["entry_count"]),
        }
        for row in rows
    ]


def list_device_variants() -> list[dict[str, Any]]:
    """Return groups of distinct target_device spellings with the same normalized name."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in list_device_counts():
        key = device_key(item["device"])
        if key:
            grouped.setdefault(key, []).append(item)
    variants: list[dict[str, Any]] = []
    for key, devices in sorted(grouped.items()):
        if len(devices) < 2:
            continue
        devices.sort(key=lambda item: (-item["entry_count"], item["device"]))
        variants.append(
            {
                "key": key,
                "entry_count": sum(item["entry_count"] for item in devices),
                "devices": devices,
            }
        )
    return variants


_GROUP_EXPR = (
    "CASE WHEN instr(entries.path, '/') > 0 "
    "THEN substr(entries.path, 1, instr(entries.path, '/') - 1) ELSE '' END"
)


def archive_groups(
    location: str = "",
    no_usb: bool | None = None,
    no_guide: bool = False,
    conflict: bool = False,
    needs_extract: bool = False,
    missing_device: bool = False,
    over_15gb: bool = False,
) -> list[dict[str, Any]]:
    """Return entry counts and total sizes grouped by top-level group and platform."""
    clean_location = _normalize_location(location)
    conditions: list[str] = []
    params: list[Any] = []
    if no_usb is not None:
        conditions.append("entries.no_usb = ?")
        params.append(1 if no_usb else 0)
    if clean_location:
        conditions.append("entries.location = ?")
        params.append(clean_location)
    conditions.extend(
        _quick_filter_conditions(
            no_guide=no_guide,
            conflict=conflict,
            needs_extract=needs_extract,
            missing_device=missing_device,
            over_15gb=over_15gb,
        )
    )
    where_sql = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    try:
        with session_scope() as conn:
            rows = conn.execute(
                f"SELECT {_GROUP_EXPR} AS group_name, entries.platform, "
                "COUNT(*) AS entry_count, COALESCE(SUM(entries.size_bytes), 0) AS total_bytes "
                f"FROM entries{where_sql} GROUP BY group_name, entries.platform "
                "ORDER BY group_name COLLATE NOCASE, entries.platform COLLATE NOCASE",
                params,
            ).fetchall()
    except sqlite3.Error as exc:
        log.warning("could not list archive groups: %s", exc)
        return []
    return [
        {
            "group": str(row["group_name"]),
            "platform": str(row["platform"]),
            "entry_count": int(row["entry_count"]),
            "total_bytes": int(row["total_bytes"]),
        }
        for row in rows
    ]


def archive_entries(
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    group: str = "",
    no_usb: bool | None = None,
    location: str = "",
    no_guide: bool = False,
    conflict: bool = False,
    needs_extract: bool = False,
    missing_device: bool = False,
    over_15gb: bool = False,
) -> dict[str, Any]:
    """List indexed entries ordered by group/platform/title and grouped into sections."""
    limit = _bounded_int(limit, DEFAULT_LIMIT, 1, MAX_LIMIT)
    offset = _bounded_int(offset, 0, 0)
    group = group.strip() if isinstance(group, str) else ""
    clean_location = _normalize_location(location)
    conditions: list[str] = []
    where_params: list[Any] = []
    if group:
        conditions.append("substr(entries.path, 1, length(?) + 1) = ? || '/'")
        where_params.extend([group, group])
    if no_usb is not None:
        conditions.append("entries.no_usb = ?")
        where_params.append(1 if no_usb else 0)
    if clean_location:
        conditions.append("entries.location = ?")
        where_params.append(clean_location)
    conditions.extend(
        _quick_filter_conditions(
            no_guide=no_guide,
            conflict=conflict,
            needs_extract=needs_extract,
            missing_device=missing_device,
            over_15gb=over_15gb,
        )
    )
    where_sql = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    columns = ", ".join(f"entries.{column}" for column in ENTRY_COLUMNS)
    try:
        with session_scope() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) FROM entries{where_sql}", where_params
            ).fetchone()[0]
            rows = conn.execute(
                f"SELECT {columns} FROM entries{where_sql} "
                f"ORDER BY {_GROUP_EXPR} COLLATE NOCASE, entries.platform COLLATE NOCASE, "
                "entries.title COLLATE NOCASE, entries.path, entries.location LIMIT ? OFFSET ?",
                (*where_params, limit, offset),
            ).fetchall()
            conflicts = _conflict_keys(conn)
    except sqlite3.Error as exc:
        log.warning("archive listing failed: %s", exc)
        return {"total": 0, "items": [], "sections": []}
    items: list[dict[str, Any]] = []
    sections: list[dict[str, Any]] = []
    for row in rows:
        item = entry_to_dict(row)
        item["conflict"] = (item["location"], item["path"]) in conflicts
        group = item["path"].split("/", 1)[0] if "/" in item["path"] else ""
        item["group_name"] = group
        items.append(item)
        if (
            not sections
            or sections[-1]["group"] != group
            or sections[-1]["platform"] != item["platform"]
        ):
            sections.append({"group": group, "platform": item["platform"], "items": []})
        sections[-1]["items"].append(item)
    return {"total": int(total), "items": items, "sections": sections}
