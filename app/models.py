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
