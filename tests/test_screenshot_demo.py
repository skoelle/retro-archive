# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Tests for the deterministic demo archive used for documentation screenshots."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from tools.screenshots.demo_data import build_demo_environment

FIXED_NOW = datetime(2026, 12, 31, 18, 0, tzinfo=timezone.utc)
EXPECTED_ENTRIES = 22


def _file_tree(root: Path) -> list[tuple[str, int]]:
    return sorted(
        (
            path.relative_to(root).as_posix(),
            path.stat().st_size,
        )
        for path in root.rglob("*")
        if path.is_file()
    )


def _entry_rows(settings) -> list[tuple[object, ...]]:
    conn = sqlite3.connect(settings.db_path)
    try:
        return conn.execute(
            "SELECT location, path, title, kind, platform, target_device, size_bytes, "
            "has_guide, no_usb, needs_extract FROM entries ORDER BY location, path"
        ).fetchall()
    finally:
        conn.close()


def _job_rows(settings) -> list[tuple[object, ...]]:
    conn = sqlite3.connect(settings.db_path)
    try:
        return conn.execute(
            "SELECT url, title, status, total_bytes, completed_bytes, error, created_at, "
            "finished_at, files, category_group, category_platform, category_kind, "
            "category_status, category_path, category_error, items FROM jobs ORDER BY id"
        ).fetchall()
    finally:
        conn.close()


def test_demo_environment_is_deterministic(tmp_path):
    first = build_demo_environment(tmp_path / "first", now=FIXED_NOW)
    second = build_demo_environment(tmp_path / "second", now=FIXED_NOW)

    for name in ("archive", "cloud"):
        assert _file_tree(first.archive_root.parent / name) == _file_tree(
            second.archive_root.parent / name
        )
    assert _entry_rows(first) == _entry_rows(second)
    assert _job_rows(first) == _job_rows(second)

    conn = sqlite3.connect(first.db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == EXPECTED_ENTRIES
        assert conn.execute(
            "SELECT COUNT(*) FROM entries WHERE location = 'local'"
        ).fetchone()[0] == 20
        assert conn.execute(
            "SELECT COUNT(*) FROM entries WHERE location = 'cloud'"
        ).fetchone()[0] == 2
        assert conn.execute(
            "SELECT COUNT(*) FROM entries WHERE has_guide = 1"
        ).fetchone()[0] == 5
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 7
    finally:
        conn.close()

    assert (first.backup_dir / "archive-20261230-003000.db").is_file()


def test_demo_environment_can_be_rebuilt_in_place(tmp_path):
    work_dir = tmp_path / "demo"
    first = build_demo_environment(work_dir, now=FIXED_NOW)
    first_rows = _entry_rows(first)
    second = build_demo_environment(work_dir, now=FIXED_NOW)
    assert _entry_rows(second) == first_rows
    assert len(_file_tree(work_dir / "archive")) > 0


def test_demo_metadata_uses_only_fictional_example_urls(tmp_path):
    settings = build_demo_environment(tmp_path / "demo", now=FIXED_NOW)
    for root in (settings.archive_root, settings.cloud_root):
        for meta_path in root.rglob("meta.yaml"):
            meta = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
            source_url = meta["source"]["url"]
            assert urlsplit(source_url).hostname == "example.org"
            guide = meta.get("getting_started")
            if guide:
                assert urlsplit(guide["url"]).hostname == "example.org"
        for path in root.rglob("*"):
            if not path.is_file() or path.suffix not in {".yaml", ".txt", ".c", ".conf"}:
                continue
            text = path.read_text(encoding="utf-8")
            assert "fritz.box" not in text
            assert "/volume1" not in text
            assert "/home/" not in text
