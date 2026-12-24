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
DEFAULT_LIMIT = 50
MAX_LIMIT = 200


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


def search_entries(
    query: str = "",
    platform: str = "",
    kind: str = "",
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
) -> dict[str, Any]:
    """Search indexed entries. Returns {"total": int, "items": [...]}."""
    limit = _bounded_int(limit, DEFAULT_LIMIT, 1, MAX_LIMIT)
    offset = _bounded_int(offset, 0, 0)
    platform = platform.strip() if isinstance(platform, str) else ""
    kind = kind.strip() if isinstance(kind, str) else ""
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
    where_sql = f" WHERE {' AND '.join(where)}" if where else ""
    columns = ", ".join(f"entries.{column}" for column in ENTRY_COLUMNS)
    if fts_query is not None:
        order = "bm25(entries_fts), entries.title COLLATE NOCASE, entries.path"
    else:
        order = "entries.title COLLATE NOCASE, entries.path"
    try:
        with session_scope() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) {base}{where_sql}", params
            ).fetchone()[0]
            rows = conn.execute(
                f"SELECT {columns} {base}{where_sql} ORDER BY {order} LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
    except sqlite3.Error as exc:
        log.warning("archive search failed: %s", exc)
        return {"total": 0, "items": []}
    return {"total": int(total), "items": [entry_to_dict(row) for row in rows]}


def _distinct(column: str) -> list[str]:
    if column not in ("platform", "kind"):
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


def list_platforms() -> list[str]:
    """Return the platforms present in the index for filter selects."""
    return _distinct("platform")


def list_kinds() -> list[str]:
    """Return the kinds present in the index for filter selects."""
    return _distinct("kind")
