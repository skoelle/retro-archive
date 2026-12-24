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
    assert rows == [("schema_version", "1")]
