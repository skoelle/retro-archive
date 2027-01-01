# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import sqlite3

import pytest

from app import db


def test_session_scope_requires_init(monkeypatch):
    monkeypatch.setattr(db, "_db_path", None)
    with pytest.raises(RuntimeError):
        with db.session_scope():
            pass


def test_connect_uses_wal_and_busy_timeout(tmp_path):
    path = tmp_path / "archive.db"
    db.init_db(path)
    with db.session_scope() as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    assert mode.lower() == "wal"
    assert timeout == 10000
    assert db.is_locked_error(sqlite3.OperationalError("database is locked")) is True
    assert db.is_locked_error(sqlite3.OperationalError("database is busy")) is True
    assert db.is_locked_error(sqlite3.OperationalError("no such table")) is False
    assert db.is_locked_error(RuntimeError("database is locked")) is False


def test_init_db_and_commit_rollback(tmp_path):
    db.init_db(tmp_path / "archive.db")
    with db.session_scope() as conn:
        conn.execute("INSERT INTO schema_meta (key, value) VALUES ('k', 'v1')")
    with pytest.raises(RuntimeError):
        with db.session_scope() as conn:
            conn.execute("UPDATE schema_meta SET value = 'v2' WHERE key = 'k'")
            raise RuntimeError("boom")
    with db.session_scope() as conn:
        row = conn.execute("SELECT value FROM schema_meta WHERE key = 'k'").fetchone()
    assert row["value"] == "v1"


def test_init_db_is_idempotent(tmp_path):
    path = tmp_path / "archive.db"
    db.init_db(path)
    db.init_db(path)
    conn = sqlite3.connect(path)
    try:
        rows = conn.execute("SELECT key, value FROM schema_meta").fetchall()
    finally:
        conn.close()
    assert rows == [("schema_version", "12")]


def test_migrates_v1_database(tmp_path):
    path = tmp_path / "archive.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute("INSERT INTO schema_meta (key, value) VALUES ('schema_version', '1')")
    conn.commit()
    conn.close()
    db.init_db(path)
    with db.session_scope() as conn:
        version = conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
        table = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'jobs'"
        ).fetchone()
    assert version["value"] == "12"
    assert table is not None


def test_migrates_v2_to_v3_and_keeps_jobs(tmp_path):
    path = tmp_path / "archive.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute("INSERT INTO schema_meta (key, value) VALUES ('schema_version', '2')")
    for statement in db.MIGRATIONS[2]:
        conn.execute(statement)
    conn.execute(
        "INSERT INTO jobs (url, title, note, status, gid, total_bytes, completed_bytes, "
        "created_at, finished_at) VALUES (?, ?, ?, 'done', 'gid-old', 100, 100, 't0', 't1')",
        ("https://example.org/old.zip", "Old", "Keep"),
    )
    conn.commit()
    conn.close()
    db.init_db(path)
    with db.session_scope() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE url = 'https://example.org/old.zip'").fetchone()
        version = conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
    assert version["value"] == "12"
    assert row is not None
    assert row["title"] == "Old" and row["note"] == "Keep"
    assert row["status"] == "done" and row["gid"] == "gid-old"
    assert row["total_bytes"] == 100 and row["completed_bytes"] == 100
    assert row["files"] == "[]"
    assert row["hidden_at"] is None
    for column in (
        "category_group",
        "category_platform",
        "category_kind",
        "category_target_device",
        "category_status",
        "category_path",
        "category_error",
    ):
        assert row[column] is None


def test_jobs_partial_unique_index(tmp_path):
    db.init_db(tmp_path / "archive.db")
    url = "https://example.org/a.zip"
    with db.session_scope() as conn:
        conn.execute(
            "INSERT INTO jobs (url, status, created_at) VALUES (?, 'queued', 'x')", (url,)
        )
    with pytest.raises(sqlite3.IntegrityError):
        with db.session_scope() as conn:
            conn.execute(
                "INSERT INTO jobs (url, status, created_at) VALUES (?, 'running', 'x')", (url,)
            )
    with db.session_scope() as conn:
        conn.execute("UPDATE jobs SET status = 'failed' WHERE id = 1")
    with db.session_scope() as conn:
        conn.execute(
            "INSERT INTO jobs (url, status, created_at) VALUES (?, 'queued', 'x')", (url,)
        )
    with db.session_scope() as conn:
        conn.execute("UPDATE jobs SET status = 'done' WHERE id = 2")
    with db.session_scope() as conn:
        conn.execute(
            "INSERT INTO jobs (url, status, created_at) VALUES (?, 'queued', 'x')", (url,)
        )
        count = conn.execute("SELECT COUNT(*) FROM jobs WHERE url = ?", (url,)).fetchone()[0]
    assert count == 3


def test_v4_creates_entries_and_fts5_tables(tmp_path):
    path = tmp_path / "archive.db"
    db.init_db(path)
    with db.session_scope() as conn:
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            ).fetchall()
        }
        fts_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'entries_fts'"
        ).fetchone()["sql"]
        conn.execute(
            "INSERT INTO entries (path, folder_name, title, platform, kind, tags, notes) "
            "VALUES ('01_Collections/Amiga/Test', 'Test', 'Amiga Vision', 'Amiga', "
            "'collection', '[\"aga\"]', 'demo pack')"
        )
        entry_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO entries_fts (rowid, title, platform, kind, tags, notes, folder_name) "
            "VALUES (?, 'Amiga Vision', 'Amiga', 'collection', 'aga', 'demo pack', 'Test')",
            (entry_id,),
        )
    assert {"entries", "entries_fts", "jobs"} <= tables
    assert "USING fts5" in fts_sql
    with db.session_scope() as conn:
        rows = conn.execute(
            "SELECT e.title FROM entries_fts f JOIN entries e ON e.id = f.rowid "
            "WHERE entries_fts MATCH 'Ami*'"
        ).fetchall()
    assert [row["title"] for row in rows] == ["Amiga Vision"]


def test_migrates_v5_to_v6_preserves_index_rows(tmp_path):
    path = tmp_path / "archive.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute("INSERT INTO schema_meta (key, value) VALUES ('schema_version', '5')")
    for version in (2, 3, 4, 5):
        for statement in db.MIGRATIONS[version]:
            conn.execute(statement)
    cur = conn.execute(
        "INSERT INTO entries (path, folder_name, title, platform, kind, target_device) "
        "VALUES ('11_Device_Images/MiSTer/Pack', 'Pack', 'MiSTer Pack', 'MiSTer', "
        "'device_image', 'MiSTer')"
    )
    conn.execute(
        "INSERT INTO entries_fts (rowid, title, platform, kind, tags, notes, folder_name) "
        "VALUES (?, 'MiSTer Pack', 'MiSTer', 'device_image', '', '', 'Pack')",
        (cur.lastrowid,),
    )
    conn.commit()
    conn.close()
    db.init_db(path)
    with db.session_scope() as conn:
        version = conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()["value"]
        rows = conn.execute(
            "SELECT e.title, e.target_device FROM entries_fts f "
            "JOIN entries e ON e.id = f.rowid WHERE entries_fts MATCH 'MiSTer*'"
        ).fetchall()
        fts_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'entries_fts'"
        ).fetchone()["sql"]
    assert version == "12"
    assert "target_device" in fts_sql
    assert [(row["title"], row["target_device"]) for row in rows] == [
        ("MiSTer Pack", "MiSTer")
    ]
