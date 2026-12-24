# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Job status constants and row serialization for the SQLite index."""
from __future__ import annotations

import sqlite3
from typing import Any

JOB_STATUSES = ("queued", "running", "done", "failed", "cancelled")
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
)


def job_to_dict(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    """Convert a jobs row into the API/UI dictionary."""
    return {name: row[name] for name in JOB_COLUMNS}
