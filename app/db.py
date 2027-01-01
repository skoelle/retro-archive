# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""SQLite connection handling, PRAGMAs and schema versioning."""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 12

MIGRATIONS: dict[int, tuple[str, ...]] = {
    2: (
        """
        CREATE TABLE jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued', 'running', 'done', 'failed', 'cancelled')),
            gid TEXT UNIQUE,
            total_bytes INTEGER NOT NULL DEFAULT 0,
            completed_bytes INTEGER NOT NULL DEFAULT 0,
            error TEXT,
            created_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT
        )
        """,
        """
        CREATE UNIQUE INDEX uq_jobs_active_url
            ON jobs(url)
            WHERE status IN ('queued', 'running', 'done')
        """,
    ),
    3: (
        "ALTER TABLE jobs ADD COLUMN files TEXT NOT NULL DEFAULT '[]'",
        "DROP INDEX IF EXISTS uq_jobs_active_url",
        """
        CREATE UNIQUE INDEX uq_jobs_active_url
            ON jobs(url)
            WHERE status IN ('queued', 'running')
        """,
    ),
    4: (
        """
        CREATE TABLE entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            path TEXT NOT NULL UNIQUE,
            folder_name TEXT NOT NULL,
            title TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT '',
            platform TEXT NOT NULL DEFAULT '',
            target_device TEXT,
            packaging TEXT NOT NULL DEFAULT '',
            needs_extract INTEGER NOT NULL DEFAULT 0
                CHECK (needs_extract IN (0, 1)),
            size_bytes INTEGER NOT NULL DEFAULT 0,
            source_url TEXT,
            source_added TEXT,
            tags TEXT NOT NULL DEFAULT '[]',
            usb INTEGER NOT NULL DEFAULT 0
                CHECK (usb IN (0, 1)),
            duplicate_of TEXT,
            notes TEXT NOT NULL DEFAULT ''
        )
        """,
        "CREATE INDEX idx_entries_platform ON entries(platform)",
        "CREATE INDEX idx_entries_kind ON entries(kind)",
        """
        CREATE VIRTUAL TABLE entries_fts USING fts5(
            title,
            platform,
            kind,
            tags,
            notes,
            folder_name,
            tokenize = 'unicode61 remove_diacritics 2'
        )
        """,
    ),
    5: (
        "ALTER TABLE jobs ADD COLUMN category_group TEXT",
        "ALTER TABLE jobs ADD COLUMN category_platform TEXT",
        "ALTER TABLE jobs ADD COLUMN category_kind TEXT",
        "ALTER TABLE jobs ADD COLUMN category_status TEXT",
        "ALTER TABLE jobs ADD COLUMN category_path TEXT",
        "ALTER TABLE jobs ADD COLUMN category_error TEXT",
        "CREATE INDEX idx_jobs_pending_category ON jobs(id) "
        "WHERE status = 'done' AND category_status = 'pending'",
    ),
    6: (
        "DROP TABLE IF EXISTS entries_fts",
        """
        CREATE VIRTUAL TABLE entries_fts USING fts5(
            title,
            platform,
            kind,
            tags,
            notes,
            folder_name,
            target_device,
            tokenize = 'unicode61 remove_diacritics 2'
        )
        """,
        """
        INSERT INTO entries_fts (rowid, title, platform, kind, tags, notes, folder_name, target_device)
        SELECT id, title, platform, kind, tags, notes, folder_name, COALESCE(target_device, '')
        FROM entries
        """,
        "CREATE INDEX IF NOT EXISTS idx_entries_target_device ON entries(target_device)",
    ),
    7: (
        "ALTER TABLE jobs ADD COLUMN guide_url TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE entries ADD COLUMN has_guide INTEGER NOT NULL DEFAULT 0 "
        "CHECK (has_guide IN (0, 1))",
    ),
    8: (
        "ALTER TABLE jobs ADD COLUMN category_target_device TEXT",
    ),
    9: (
        "ALTER TABLE jobs ADD COLUMN items TEXT NOT NULL DEFAULT '[]'",
    ),
    10: (
        "ALTER TABLE jobs ADD COLUMN hidden_at TEXT",
    ),
    11: (
        "ALTER TABLE jobs ADD COLUMN category_location TEXT NOT NULL DEFAULT 'local'",
        """
        CREATE TABLE entries_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            location TEXT NOT NULL DEFAULT 'local',
            path TEXT NOT NULL,
            folder_name TEXT NOT NULL,
            title TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT '',
            platform TEXT NOT NULL DEFAULT '',
            target_device TEXT,
            packaging TEXT NOT NULL DEFAULT '',
            needs_extract INTEGER NOT NULL DEFAULT 0
                CHECK (needs_extract IN (0, 1)),
            size_bytes INTEGER NOT NULL DEFAULT 0,
            source_url TEXT,
            source_added TEXT,
            tags TEXT NOT NULL DEFAULT '[]',
            usb INTEGER NOT NULL DEFAULT 0
                CHECK (usb IN (0, 1)),
            has_guide INTEGER NOT NULL DEFAULT 0
                CHECK (has_guide IN (0, 1)),
            duplicate_of TEXT,
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE(location, path)
        )
        """,
        """
        INSERT INTO entries_new (
            id, location, path, folder_name, title, kind, platform, target_device,
            packaging, needs_extract, size_bytes, source_url, source_added, tags, usb,
            has_guide, duplicate_of, notes
        )
        SELECT
            id, 'local', path, folder_name, title, kind, platform, target_device,
            packaging, needs_extract, size_bytes, source_url, source_added, tags, usb,
            has_guide, duplicate_of, notes
        FROM entries
        """,
        "DROP TABLE entries",
        "ALTER TABLE entries_new RENAME TO entries",
        "CREATE INDEX idx_entries_platform ON entries(platform)",
        "CREATE INDEX idx_entries_kind ON entries(kind)",
        "CREATE INDEX idx_entries_target_device ON entries(target_device)",
        "CREATE INDEX idx_entries_location ON entries(location)",
    ),
    12: (
        "ALTER TABLE entries ADD COLUMN no_usb INTEGER NOT NULL DEFAULT 0 "
        "CHECK (no_usb IN (0, 1))",
    ),
}

_db_path: Path | None = None


def utcnow() -> datetime:
    """Naive UTC timestamp (stored as UTC everywhere)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def utc_iso(now: datetime | None = None) -> str:
    """Format a UTC timestamp as an ISO string with a trailing Z."""
    value = now or utcnow()
    return value.replace(microsecond=0).isoformat() + "Z"


def iso(dt: datetime | None) -> str | None:
    """Format a naive UTC datetime as an ISO string with a trailing Z."""
    return dt.isoformat() + "Z" if dt else None


def is_locked_error(exc: BaseException) -> bool:
    """Return True for transient SQLite busy/locked errors."""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    message = str(exc).lower()
    return "locked" in message or "busy" in message


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )
    row = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
    current = int(row["value"]) if row else 1
    if current > SCHEMA_VERSION:
        raise RuntimeError(f"database schema {current} is newer than supported {SCHEMA_VERSION}")
    for version in sorted(MIGRATIONS):
        if version > current:
            for statement in MIGRATIONS[version]:
                conn.execute(statement)
            current = version
    conn.execute(
        "INSERT INTO schema_meta (key, value) VALUES ('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(current),),
    )


def init_db(path: Path) -> None:
    """Create or migrate the schema and remember the DB path."""
    global _db_path
    conn = connect(path)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        _migrate(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    _db_path = path


@contextmanager
def session_scope() -> Iterator[sqlite3.Connection]:
    """Yield a connection, commit on success, roll back on error."""
    if _db_path is None:
        raise RuntimeError("Database not initialised")
    conn = connect(_db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
