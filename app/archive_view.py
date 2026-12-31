# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Builds hierarchical group view models for the archive UI."""
from __future__ import annotations

import hashlib
from typing import Any

_GROUP_ICONS = {
    "01": "collection",
    "02": "game",
    "04": "roms",
    "07": "metadata",
    "11": "device",
    "12": "device",
    "13": "device_pack",
    "51": "bbs",
    "52": "sound",
    "53": "graphics",
    "54": "documentation",
    "55": "cheats",
    "56": "literature",
    "57": "novels",
    "58": "tools",
    "59": "documentation",
    "81": "emulator",
    "82": "system",
    "83": "tools",
    "84": "savegame",
    "85": "mods",
    "86": "print",
    "91": "media",
    "92": "photos",
    "93": "toys",
    "94": "media",
}


def platform_anchor(group_name: str, platform: str) -> str:
    """Return a stable HTML id for a group/platform section."""
    raw = f"{group_name or ''}\0{platform or ''}".encode("utf-8")
    return f"platform-{hashlib.sha256(raw).hexdigest()[:12]}"


def _family(code: str) -> dict[str, Any]:
    if not code.isdigit():
        return {"key": "other", "title": "Other groups", "sort": 10**9}
    decade = (int(code) // 10) * 10
    start = max(decade, 1)
    return {
        "key": f"{decade // 10}x",
        "title": f"Groups {start:02d}–{decade + 9:02d}",
        "sort": decade,
    }


def group_info(group_name: str) -> dict[str, Any]:
    """Return display metadata for a top-level group folder name."""
    raw = group_name if isinstance(group_name, str) else ""
    prefix, separator, suffix = raw.partition("_")
    code = prefix if prefix.isdigit() else ""
    label_source = suffix if code and separator and suffix else raw
    name = label_source.replace("_", " ").strip() or raw or "Root"
    family = _family(code)
    return {
        "group": raw,
        "code": code,
        "name": name,
        "icon": _GROUP_ICONS.get(code, "fallback"),
        **family,
    }


def build_group_choices(group_names: list[str]) -> list[dict[str, Any]]:
    """Build readable, family-grouped select choices for taxonomy groups."""
    families: dict[str, dict[str, Any]] = {}
    for group_name in group_names:
        info = group_info(group_name)
        family_key = info["key"]
        family = families.setdefault(
            family_key,
            {
                "key": family_key,
                "title": info["title"],
                "sort": info["sort"],
                "groups": [],
            },
        )
        family["groups"].append(
            {
                "value": info["group"],
                "code": info["code"],
                "name": info["name"],
                "icon": info["icon"],
            }
        )
    return sorted(families.values(), key=lambda item: (item["sort"], item["key"]))


def build_group_overview(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group flat group/platform rows into digit-range families and group blocks."""
    families: dict[str, dict[str, Any]] = {}
    groups: dict[str, dict[str, Any]] = {}
    next_offsets: dict[str, int] = {}
    for row in rows:
        info = group_info(row.get("group", ""))
        family_key = info["key"]
        family = families.setdefault(
            family_key,
            {
                "key": family_key,
                "title": info["title"],
                "sort": info["sort"],
                "entry_count": 0,
                "total_bytes": 0,
                "groups": [],
            },
        )
        raw_group = info["group"]
        group = groups.get(raw_group)
        if group is None:
            group = {
                **info,
                "entry_count": 0,
                "total_bytes": 0,
                "platforms": [],
            }
            groups[raw_group] = group
            family["groups"].append(group)
        entry_count = int(row.get("entry_count") or 0)
        total_bytes = int(row.get("total_bytes") or 0)
        family["entry_count"] += entry_count
        family["total_bytes"] += total_bytes
        group["entry_count"] += entry_count
        group["total_bytes"] += total_bytes
        platform = str(row.get("platform") or "")
        first_offset = next_offsets.get(raw_group, 0)
        group["platforms"].append(
            {
                "platform": platform,
                "entry_count": entry_count,
                "total_bytes": total_bytes,
                "anchor": platform_anchor(raw_group, platform),
                "first_offset": first_offset,
            }
        )
        next_offsets[raw_group] = first_offset + entry_count
    return sorted(families.values(), key=lambda item: (item["sort"], item["key"]))


def build_entry_families(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Nest entry sections into digit-range, group and platform containers."""
    families: dict[str, dict[str, Any]] = {}
    groups: dict[str, dict[str, Any]] = {}
    for section in sections:
        info = group_info(section.get("group", ""))
        family_key = info["key"]
        family = families.setdefault(
            family_key,
            {
                "key": family_key,
                "title": info["title"],
                "sort": info["sort"],
                "groups": [],
            },
        )
        raw_group = info["group"]
        group = groups.get(raw_group)
        if group is None:
            group = {**info, "platforms": []}
            groups[raw_group] = group
            family["groups"].append(group)
        platform = str(section.get("platform") or "")
        group["platforms"].append(
            {
                "platform": platform,
                "anchor": platform_anchor(raw_group, platform),
                "items": section.get("items") or [],
            }
        )
    return sorted(families.values(), key=lambda item: (item["sort"], item["key"]))
