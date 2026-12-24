# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

from app.db import session_scope


def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_startup_prepares_dirs_and_db(client, cfg):
    assert cfg.config_dir.is_dir()
    assert cfg.logs_dir.is_dir()
    assert cfg.inbound_dir.is_dir()
    assert cfg.db_path.is_file()
    with session_scope() as conn:
        row = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
    assert row is not None
    assert row["value"] == "1"
