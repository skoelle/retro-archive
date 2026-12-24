# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

from app.db import session_scope


def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_index_page(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "Retro Archive" in r.text
    assert "/static/style.css" in r.text
    assert 'rel="icon"' in r.text and "/static/favicon.svg" in r.text


def test_favicon(client):
    r = client.get("/static/favicon.svg")
    assert r.status_code == 200
    assert "image/svg+xml" in r.headers["content-type"]
    assert "<svg" in r.text


def test_static_assets(client):
    r = client.get("/static/style.css")
    assert r.status_code == 200
    assert "text/css" in r.headers["content-type"]
    assert client.get("/static/missing.css").status_code == 404


def test_startup_prepares_dirs_and_db(client, cfg):
    assert cfg.config_dir.is_dir()
    assert cfg.logs_dir.is_dir()
    assert cfg.inbound_dir.is_dir()
    assert cfg.db_path.is_file()
    with session_scope() as conn:
        row = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
    assert row is not None
    assert row["value"] == "1"
