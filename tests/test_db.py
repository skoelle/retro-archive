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
    assert rows == [("schema_version", "2")]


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
    assert version["value"] == "2"
    assert table is not None


def test_jobs_partial_unique_index(tmp_path):
    db.init_db(tmp_path / "archive.db")
    with db.session_scope() as conn:
        conn.execute(
            "INSERT INTO jobs (url, status, created_at) VALUES ('https://example.org/a.zip', 'queued', 'x')"
        )
    with pytest.raises(sqlite3.IntegrityError):
        with db.session_scope() as conn:
            conn.execute(
                "INSERT INTO jobs (url, status, created_at) "
                "VALUES ('https://example.org/a.zip', 'running', 'x')"
            )
    with db.session_scope() as conn:
        conn.execute("UPDATE jobs SET status = 'failed' WHERE id = 1")
    with db.session_scope() as conn:
        conn.execute(
            "INSERT INTO jobs (url, status, created_at) VALUES ('https://example.org/a.zip', 'queued', 'x')"
        )
    with db.session_scope() as conn:
        conn.execute("UPDATE jobs SET status = 'done' WHERE id = 2")
    with pytest.raises(sqlite3.IntegrityError):
        with db.session_scope() as conn:
            conn.execute(
                "INSERT INTO jobs (url, status, created_at) "
                "VALUES ('https://example.org/a.zip', 'queued', 'x')"
            )
