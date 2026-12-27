# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db, scanner
from app.config import Settings
from app.main import create_app
from app.models import entry_to_dict


def _cfg(tmp_path: Path, root: Path) -> Settings:
    return Settings(archive_root=root, config_dir=tmp_path / "config")


def test_rebuild_index_reads_meta_and_skips_ignored(tmp_path, sample_archive):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(sample_archive) == 4
    with db.session_scope() as conn:
        rows = conn.execute("SELECT * FROM entries ORDER BY path").fetchall()
        fts_count = conn.execute("SELECT COUNT(*) FROM entries_fts").fetchone()[0]
        matches = conn.execute(
            "SELECT title FROM entries_fts WHERE entries_fts MATCH 'Ami*'"
        ).fetchall()
    by_path = {row["path"]: entry_to_dict(row) for row in rows}
    assert set(by_path) == {
        "01_Collections/Amiga/AmigaVision",
        "02_Games/Dreamcast/ReDream",
        "11_Device_Images/MiSTer/ImagePack",
        "81_Misc_Emulators/DOS_WIN/DOSBox",
    }
    amiga = by_path["01_Collections/Amiga/AmigaVision"]
    assert amiga["title"] == "AmigaVision 2024"
    assert amiga["folder_name"] == "AmigaVision"
    assert amiga["kind"] == "collection" and amiga["platform"] == "Amiga"
    assert amiga["tags"] == ["amiga", "aga"]
    assert amiga["no_usb"] is True and amiga["needs_extract"] is False
    assert amiga["size_bytes"] == 123456789
    assert amiga["source_url"] == "https://example.org/amigavision.7z"
    assert amiga["source_added"] == "2026-12-24"
    assert amiga["notes"] == "AGA demo pack"
    assert "custom_key" not in amiga

    redream = by_path["02_Games/Dreamcast/ReDream"]
    assert redream["target_device"] is None and redream["packaging"] == ""
    assert redream["tags"] == [] and redream["notes"] == ""
    assert redream["source_url"] is None and redream["source_added"] is None
    assert redream["no_usb"] is False and redream["needs_extract"] is False
    assert redream["size_bytes"] == 0
    assert fts_count == 4
    assert [row["title"] for row in matches] == ["AmigaVision 2024"]


def test_rebuild_index_reports_invalid_meta_issues(tmp_path, sample_archive):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    issues: list[dict[str, str]] = []
    assert scanner.rebuild_index(sample_archive, issues) == 4
    assert [item["path"] for item in issues] == ["02_Games/PS2/Broken"]
    assert "invalid meta.yaml" in issues[0]["error"]


def test_rebuild_index_is_idempotent_and_drops_stale_rows(tmp_path, sample_archive):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(sample_archive) == 4
    with db.session_scope() as conn:
        conn.execute(
            "INSERT INTO entries (path, folder_name, title) VALUES ('stale', 'stale', 'Stale')"
        )
        entry_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute("INSERT INTO entries_fts (rowid, title) VALUES (?, 'Stale')", (entry_id,))
    assert scanner.rebuild_index(sample_archive) == 4
    with db.session_scope() as conn:
        count = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        fts_count = conn.execute("SELECT COUNT(*) FROM entries_fts").fetchone()[0]
    assert count == 4 and fts_count == 4


def test_rebuild_index_skips_symlinked_dirs_and_meta(tmp_path, sample_archive):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "meta.yaml").write_text(
        "schema: 1\ntitle: \"Outside\"\nkind: collection\nplatform: Amiga\n",
        encoding="utf-8",
    )
    (sample_archive / "02_Games" / "Linked").symlink_to(outside, target_is_directory=True)
    linked_meta_folder = sample_archive / "02_Games" / "LinkedMeta"
    linked_meta_folder.mkdir()
    (linked_meta_folder / "meta.yaml").symlink_to(outside / "meta.yaml")
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(sample_archive) == 4
    with db.session_scope() as conn:
        titles = [row["title"] for row in conn.execute("SELECT title FROM entries").fetchall()]
    assert "Outside" not in titles


def test_rebuild_index_missing_root_keeps_index(tmp_path, sample_archive):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(sample_archive) == 4
    assert scanner.rebuild_index(tmp_path / "missing") is None
    with db.session_scope() as conn:
        entries = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        fts_count = conn.execute("SELECT COUNT(*) FROM entries_fts").fetchone()[0]
    assert entries == 4 and fts_count == 4


def test_rebuild_index_empty_available_root_clears_index(tmp_path, sample_archive):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(sample_archive) == 4
    empty = tmp_path / "empty-archive"
    empty.mkdir()
    assert scanner.rebuild_index(empty) == 0
    with db.session_scope() as conn:
        entries = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        fts_count = conn.execute("SELECT COUNT(*) FROM entries_fts").fetchone()[0]
    assert entries == 0 and fts_count == 0


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores chmod")
def test_rebuild_index_unreadable_root_keeps_index(tmp_path, sample_archive):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(sample_archive) == 4
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        assert scanner.rebuild_index(locked) is None
    finally:
        locked.chmod(0o755)
    with db.session_scope() as conn:
        assert conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 4


def test_index_entry_inserts_and_updates_single_entry(tmp_path, sample_archive):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    folder = sample_archive / "01_Collections" / "Amiga" / "NewEntry"
    folder.mkdir()
    meta = folder / "meta.yaml"
    meta.write_text(
        "schema: 1\ntitle: \"New Entry\"\nkind: collection\nplatform: Amiga\n",
        encoding="utf-8",
    )
    assert scanner.index_entry(sample_archive, folder) is True
    with db.session_scope() as conn:
        row = conn.execute(
            "SELECT title FROM entries WHERE path = '01_Collections/Amiga/NewEntry'"
        ).fetchone()
        match = conn.execute(
            "SELECT COUNT(*) FROM entries_fts WHERE entries_fts MATCH 'New*'"
        ).fetchone()[0]
    assert row["title"] == "New Entry" and match == 1

    meta.write_text(
        "schema: 1\ntitle: \"Updated Entry\"\nkind: collection\nplatform: Amiga\n",
        encoding="utf-8",
    )
    assert scanner.index_entry(sample_archive, folder) is True
    with db.session_scope() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM entries WHERE path = '01_Collections/Amiga/NewEntry'"
        ).fetchone()[0]
        row = conn.execute(
            "SELECT title FROM entries WHERE path = '01_Collections/Amiga/NewEntry'"
        ).fetchone()
        old_match = conn.execute(
            "SELECT COUNT(*) FROM entries_fts WHERE entries_fts MATCH 'title:New*'"
        ).fetchone()[0]
        new_match = conn.execute(
            "SELECT COUNT(*) FROM entries_fts WHERE entries_fts MATCH 'title:Updat*'"
        ).fetchone()[0]
    assert count == 1 and row["title"] == "Updated Entry"
    assert old_match == 0 and new_match == 1


def test_index_entry_rejects_invalid_meta_and_outside_folder(tmp_path, sample_archive):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    invalid = sample_archive / "02_Games" / "BadEntry"
    invalid.mkdir()
    (invalid / "meta.yaml").write_text("title: [broken\n", encoding="utf-8")
    assert scanner.index_entry(sample_archive, invalid) is False
    outside = tmp_path / "OutsideEntry"
    outside.mkdir()
    (outside / "meta.yaml").write_text(
        "schema: 1\ntitle: \"Outside\"\nkind: game\nplatform: Dreamcast\n",
        encoding="utf-8",
    )
    assert scanner.index_entry(sample_archive, outside) is False
    with db.session_scope() as conn:
        assert conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0


def test_startup_rebuilds_index(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    app = create_app(cfg, start_background=False, aria2=fake_aria2.client())
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        with db.session_scope() as conn:
            count = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    assert count == 4


def test_legacy_usb_keys_are_ignored(tmp_path, sample_archive):
    for relative, meta in (
        (
            "03_Emulators/Amiga/LegacyTrue",
            "schema: 1\ntitle: Legacy True\nkind: emulator\nplatform: Amiga\nusb: true\n",
        ),
        (
            "03_Emulators/Amiga/LegacyFalse",
            "schema: 1\ntitle: Legacy False\nkind: emulator\nplatform: Amiga\nusb: false\n",
        ),
    ):
        folder = sample_archive / relative
        folder.mkdir(parents=True)
        (folder / "meta.yaml").write_text(meta, encoding="utf-8")
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(sample_archive) == 6
    with db.session_scope() as conn:
        rows = conn.execute(
            "SELECT path, no_usb FROM entries WHERE path LIKE '03_Emulators/%' ORDER BY path"
        ).fetchall()
    assert [(row["path"], row["no_usb"]) for row in rows] == [
        ("03_Emulators/Amiga/LegacyFalse", 0),
        ("03_Emulators/Amiga/LegacyTrue", 0),
    ]
