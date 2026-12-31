# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app import db, inbound, scanner, search, sidecar
from app.config import Settings
from app.inbound import (
    InboundConflict,
    InboundError,
    InboundNotFound,
    InboundValidationError,
    categorize_item,
    human_age,
    list_inbound,
    scan_inbound,
)
from app.models import ENTRY_KINDS, TAXONOMY_GROUPS, entry_to_dict
from tests.fixtures.fake_aria2 import FakeAria2


def _cfg(tmp_path: Path, sample_archive: Path) -> Settings:
    return Settings(archive_root=sample_archive, config_dir=tmp_path / "config")


def _insert_job(
    cfg: Settings,
    url: str,
    *,
    title: str = "",
    note: str = "",
    files: tuple[str, ...] = (),
    status: str = "done",
    gid: str | None = None,
    guide_url: str = "",
) -> None:
    with db.session_scope() as conn:
        conn.execute(
            "INSERT INTO jobs (url, title, note, guide_url, status, gid, files, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, '2026-12-24T00:00:00Z')",
            (url, title, note, guide_url, status, gid, json.dumps(list(files))),
        )


async def _list(cfg: Settings, fake: FakeAria2):
    client = fake.client()
    try:
        return await list_inbound(cfg, client)
    finally:
        await client.aclose()


async def _categorize(
    cfg: Settings,
    fake: FakeAria2,
    item: str,
    platform: str,
    kind: str,
    group: str,
    target_device: str = "",
):
    client = fake.client()
    try:
        return await categorize_item(
            cfg, client, item, platform, kind, group, target_device
        )
    finally:
        await client.aclose()


def test_scan_inbound_recreates_missing_directory(tmp_path, clean_env):
    cfg = Settings(archive_root=tmp_path / "archive", config_dir=tmp_path / "config")
    cfg.archive_root.mkdir()
    assert not cfg.inbound_dir.exists()
    assert scan_inbound(cfg) == []
    assert cfg.inbound_dir.is_dir()


def test_list_inbound_reports_size_source_and_age(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    _insert_job(
        cfg,
        "https://example.org/lone.zip",
        title="Lone Title",
        note="Lone note",
        files=("lone.zip",),
    )
    items = asyncio.run(_list(cfg, fake_aria2))
    by_name = {item.name: item for item in items}
    assert list(by_name) == ["boot.img", "lone.zip", "Pack Folder"]
    assert "lone.zip.aria2" not in by_name
    lone = by_name["lone.zip"]
    assert lone.is_dir is False
    assert lone.size_bytes == (sample_archive / "_inbound" / "lone.zip").stat().st_size
    assert lone.modified_at.endswith("Z")
    assert lone.source_url == "https://example.org/lone.zip"
    assert lone.source_title == "Lone Title"
    pack = by_name["Pack Folder"]
    assert pack.is_dir is True and pack.size_bytes == sum(range(1, 26))
    assert pack.source_url is None and pack.source_title == ""
    assert by_name["boot.img"].size_bytes == 1000


def test_list_inbound_shows_hidden_prefix_and_hides_system_names(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    inbound_dir = sample_archive / "_inbound"
    (inbound_dir / "_name.zip").write_bytes(b"hidden-prefix")
    (inbound_dir / ".hidden.zip").write_bytes(b"dot-prefix")
    (inbound_dir / ".DS_Store").write_bytes(b"metadata")
    (inbound_dir / "@eaDir").mkdir()
    (inbound_dir / "#recycle").mkdir()
    items = asyncio.run(_list(cfg, fake_aria2))
    names = {item.name for item in items}
    assert "_name.zip" in names
    assert ".hidden.zip" in names
    assert ".DS_Store" not in names
    assert "@eaDir" not in names
    assert "#recycle" not in names


def test_list_inbound_hides_running_multi_staging_folder(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    items = [
        {
            "url": "https://example.org/one.zip",
            "gid": None,
            "status": "queued",
            "total_bytes": 0,
            "completed_bytes": 0,
            "error": None,
            "files": [],
        },
        {
            "url": "https://example.org/two.zip",
            "gid": None,
            "status": "queued",
            "total_bytes": 0,
            "completed_bytes": 0,
            "error": None,
            "files": [],
        },
    ]
    with db.session_scope() as conn:
        conn.execute(
            "INSERT INTO jobs (url, title, status, items, created_at) "
            "VALUES (?, ?, 'running', ?, '2026-12-24T00:00:00Z')",
            ("https://example.org/one.zip", "Multi Pack", json.dumps(items)),
        )
    inbound_dir = sample_archive / "_inbound"
    (inbound_dir / "Multi Pack").mkdir()
    (inbound_dir / "Multi Pack" / "one.zip").write_bytes(b"one")
    listed = asyncio.run(_list(cfg, fake_aria2))
    names = {item.name for item in listed}
    assert "Multi Pack" not in names
    assert "lone.zip" in names


def test_list_inbound_hides_active_downloads(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    _insert_job(
        cfg,
        "https://example.org/boot.img",
        status="running",
        gid="gid-active",
    )
    fake_aria2.statuses["gid-active"] = {
        "gid": "gid-active",
        "status": "active",
        "totalLength": "100",
        "completedLength": "10",
        "dir": str(cfg.inbound_dir),
        "files": [{"path": str(cfg.inbound_dir / "boot.img")}],
    }
    items = asyncio.run(_list(cfg, fake_aria2))
    assert "boot.img" not in {item.name for item in items}
    assert "lone.zip" in {item.name for item in items}


def test_list_inbound_survives_aria2_error(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    _insert_job(
        cfg,
        "https://example.org/boot.img",
        status="running",
        gid="gid-active",
    )
    fake_aria2.method_errors["aria2.tellStatus"] = {"code": 1, "message": "rpc down"}
    items = asyncio.run(_list(cfg, fake_aria2))
    assert "boot.img" in {item.name for item in items}


def test_list_inbound_source_uses_newest_matching_done_job(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    _insert_job(
        cfg,
        "https://example.org/old.zip",
        title="Old Source",
        files=("lone.zip",),
    )
    _insert_job(
        cfg,
        "https://example.org/new.zip",
        title="New Source",
        files=("lone.zip", "Pack Folder/nested.bin"),
    )
    by_name = {item.name: item for item in asyncio.run(_list(cfg, fake_aria2))}
    assert by_name["lone.zip"].source_title == "New Source"
    assert by_name["lone.zip"].source_url == "https://example.org/new.zip"
    assert by_name["Pack Folder"].source_title == "New Source"
    assert by_name["Pack Folder"].source_url == "https://example.org/new.zip"


def test_list_inbound_folder_size_cache_reuses_and_invalidates(
    tmp_path, sample_archive, fake_aria2, monkeypatch
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    inbound._SIZE_CACHE.clear()
    calls = {"count": 0}
    original = inbound._path_size

    def counted(path):
        calls["count"] += 1
        return original(path)

    monkeypatch.setattr(inbound, "_path_size", counted)
    first = {item.name: item for item in asyncio.run(_list(cfg, fake_aria2))}
    assert calls["count"] == 1
    assert first["Pack Folder"].size_bytes == sum(range(1, 26))

    second = {item.name: item for item in asyncio.run(_list(cfg, fake_aria2))}
    assert calls["count"] == 1
    assert second["Pack Folder"].size_bytes == sum(range(1, 26))

    folder = sample_archive / "_inbound" / "Pack Folder"
    (folder / "extra.bin").write_bytes(b"12345")
    info = folder.stat()
    os.utime(folder, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))
    third = {item.name: item for item in asyncio.run(_list(cfg, fake_aria2))}
    assert calls["count"] == 2
    assert third["Pack Folder"].size_bytes == sum(range(1, 26)) + 5


def test_list_inbound_folder_size_cache_honors_ttl(
    tmp_path, sample_archive, fake_aria2, monkeypatch
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    inbound._SIZE_CACHE.clear()
    calls = {"count": 0}
    original = inbound._path_size

    def counted(path):
        calls["count"] += 1
        return original(path)

    monkeypatch.setattr(inbound, "_path_size", counted)
    asyncio.run(_list(cfg, fake_aria2))
    assert calls["count"] == 1
    monkeypatch.setattr(inbound, "INBOUND_SIZE_TTL", 0.0)
    asyncio.run(_list(cfg, fake_aria2))
    assert calls["count"] == 2


def test_list_inbound_bounds_slow_aria2_status(
    tmp_path, sample_archive, fake_aria2, monkeypatch
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    _insert_job(
        cfg,
        "https://example.org/boot.img",
        status="running",
        gid="gid-active",
    )
    fake_aria2.statuses["gid-active"] = {
        "gid": "gid-active",
        "status": "active",
        "dir": str(cfg.inbound_dir),
        "files": [{"path": str(cfg.inbound_dir / "boot.img")}],
    }
    client = fake_aria2.client()
    original = client.tell_status

    async def slow_tell_status(*args, **kwargs):
        await asyncio.sleep(0.3)
        return await original(*args, **kwargs)

    client.tell_status = slow_tell_status
    monkeypatch.setattr(inbound, "ACTIVE_STATUS_TIMEOUT", 0.05)

    async def scenario():
        started = time.monotonic()
        try:
            items = await list_inbound(cfg, client)
        finally:
            await client.aclose()
        return time.monotonic() - started, {item.name for item in items}

    elapsed, names = asyncio.run(scenario())
    assert elapsed < 0.15
    assert "boot.img" in names
    assert "lone.zip" in names


def test_active_inbound_paths_queries_gids_concurrently(
    tmp_path, sample_archive, fake_aria2, monkeypatch
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    for index, name in enumerate(("boot.img", "lone.zip"), start=1):
        gid = f"gid-{index}"
        _insert_job(
            cfg,
            f"https://example.org/{name}",
            status="running",
            gid=gid,
        )
        fake_aria2.statuses[gid] = {
            "gid": gid,
            "status": "active",
            "dir": str(cfg.inbound_dir),
            "files": [{"path": str(cfg.inbound_dir / name)}],
        }
    client = fake_aria2.client()
    original = client.tell_status
    state = {"active": 0, "max": 0}

    async def measured_tell_status(*args, **kwargs):
        state["active"] += 1
        state["max"] = max(state["max"], state["active"])
        try:
            await asyncio.sleep(0.02)
            return await original(*args, **kwargs)
        finally:
            state["active"] -= 1

    client.tell_status = measured_tell_status
    monkeypatch.setattr(inbound, "ACTIVE_STATUS_TIMEOUT", 1.0)

    async def scenario():
        try:
            return {item.name for item in await list_inbound(cfg, client)}
        finally:
            await client.aclose()

    names = asyncio.run(scenario())
    assert state["max"] == 2
    assert "boot.img" not in names
    assert "lone.zip" not in names


def test_human_age():
    now = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)
    assert human_age("2026-12-24T11:59:30Z", now) == "just now"
    assert human_age("2026-12-24T11:55:00Z", now) == "5m ago"
    assert human_age("2026-12-24T09:00:00Z", now) == "3h ago"
    assert human_age("2026-12-22T12:00:00Z", now) == "2d ago"
    assert human_age("not-a-date", now) == "not-a-date"


def test_categorize_single_file_wraps_and_stores_source(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    _insert_job(
        cfg,
        "https://example.org/lone.zip",
        title="Lone Title",
        note="from inbox",
        files=("lone.zip",),
    )
    source = sample_archive / "_inbound" / "lone.zip"
    original = source.read_bytes()
    result = asyncio.run(
        _categorize(cfg, fake_aria2, "lone.zip", "Amiga", "collection", "01_Collections")
    )
    target = sample_archive / "01_Collections" / "Amiga" / "lone"
    assert result["path"] == "01_Collections/Amiga/lone"
    assert result["title"] == "Lone Title"
    assert result["packaging"] == "archive"
    assert result["source_url"] == "https://example.org/lone.zip"
    assert not source.exists()
    assert (target / "lone.zip").read_bytes() == original
    meta = sidecar.read_meta(target)
    assert meta == {
        "schema": 1,
        "title": "Lone Title",
        "kind": "collection",
        "platform": "Amiga",
        "target_device": None,
        "packaging": "archive",
        "needs_extract": False,
        "size_bytes": len(original),
        "source": {
            "url": "https://example.org/lone.zip",
            "added": datetime.now(timezone.utc).date().isoformat(),
        },
        "tags": [],
        "no_usb": False,
        "duplicate_of": None,
        "notes": "from inbox",
    }
    with db.session_scope() as conn:
        row = conn.execute(
            "SELECT * FROM entries WHERE path = '01_Collections/Amiga/lone'"
        ).fetchone()
    assert row is not None
    entry = entry_to_dict(row)
    assert entry["title"] == "Lone Title" and entry["platform"] == "Amiga"
    found = search.search_entries("Lone")
    assert found["total"] == 1 and found["items"][0]["path"] == "01_Collections/Amiga/lone"


def test_categorize_hidden_prefixed_file_sanitizes_entry_name(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    source = sample_archive / "_inbound" / "_name.zip"
    original = b"hidden-prefix-archive"
    source.write_bytes(original)
    result = asyncio.run(
        _categorize(cfg, fake_aria2, "_name.zip", "Amiga", "collection", "01_Collections")
    )
    target = sample_archive / "01_Collections" / "Amiga" / "name"
    assert result["entry_name"] == "name"
    assert result["path"] == "01_Collections/Amiga/name"
    assert not source.exists()
    assert (target / "_name.zip").read_bytes() == original
    with db.session_scope() as conn:
        row = conn.execute(
            "SELECT path FROM entries WHERE path = '01_Collections/Amiga/name'"
        ).fetchone()
    assert row is not None


def test_categorize_folder_sanitizes_leading_hidden_and_space_chars(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    folder = sample_archive / "_inbound" / " ._Pack"
    folder.mkdir()
    (folder / "content.bin").write_bytes(b"data")
    result = asyncio.run(
        _categorize(cfg, fake_aria2, " ._Pack", "Amiga", "collection", "01_Collections")
    )
    target = sample_archive / "01_Collections" / "Amiga" / "Pack"
    assert result["entry_name"] == "Pack"
    assert result["path"] == "01_Collections/Amiga/Pack"
    assert not folder.exists()
    assert (target / "content.bin").read_bytes() == b"data"


def test_categorize_rejects_empty_sanitized_entry_name(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    source = sample_archive / "_inbound" / "_.zip"
    source.write_bytes(b"empty-name")
    with pytest.raises(InboundValidationError, match="entry name"):
        asyncio.run(
            _categorize(cfg, fake_aria2, "_.zip", "Atari ST", "metadata", "07_Metadata")
        )
    assert source.read_bytes() == b"empty-name"
    assert not (sample_archive / "07_Metadata").exists()


def test_categorize_folder_uses_job_metadata_and_indexes(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    _insert_job(
        cfg,
        "https://example.org/pack.zip",
        title="Pack Title",
        note="pack note",
        files=("Pack Folder/part_001.bin",),
    )
    result = asyncio.run(
        _categorize(
            cfg, fake_aria2, "Pack Folder", "Amiga", "collection", "01_Collections"
        )
    )
    target = sample_archive / "01_Collections" / "Amiga" / "Pack Folder"
    assert result["path"] == "01_Collections/Amiga/Pack Folder"
    assert result["packaging"] == "folder" and result["size_bytes"] == 325
    assert not (sample_archive / "_inbound" / "Pack Folder").exists()
    assert len([path for path in target.iterdir() if path.name != "meta.yaml"]) == 25
    meta = sidecar.read_meta(target)
    assert meta["title"] == "Pack Title" and meta["notes"] == "pack note"
    assert meta["packaging"] == "folder"
    assert meta["source"]["url"] == "https://example.org/pack.zip"
    found = search.search_entries("Pack Title")
    assert found["total"] == 1
    assert found["items"][0]["folder_name"] == "Pack Folder"


def test_categorize_metadata_group_and_kind(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    result = asyncio.run(
        _categorize(
            cfg, fake_aria2, "Pack Folder", "Atari ST", "metadata", "07_Metadata"
        )
    )
    target = sample_archive / "07_Metadata" / "Atari ST" / "Pack Folder"
    assert result["path"] == "07_Metadata/Atari ST/Pack Folder"
    meta = sidecar.read_meta(target)
    assert meta["kind"] == "metadata" and meta["platform"] == "Atari ST"
    found = search.search_entries("Pack Folder")
    assert found["total"] == 1
    assert found["items"][0]["path"] == "07_Metadata/Atari ST/Pack Folder"


def test_categorize_reuses_existing_platform_spelling(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(sample_archive) == 4
    result = asyncio.run(
        _categorize(
            cfg, fake_aria2, "Pack Folder", "  amiga  ", "collection", "01_Collections"
        )
    )
    target = sample_archive / "01_Collections" / "Amiga" / "Pack Folder"
    assert result["platform"] == "Amiga"
    assert result["path"] == "01_Collections/Amiga/Pack Folder"
    assert sidecar.read_meta(target)["platform"] == "Amiga"
    assert search.list_platforms() == ["Amiga", "DOS_WIN", "Dreamcast", "MiSTer"]


def test_categorize_keeps_new_platform_spelling_trimmed(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(sample_archive) == 4
    result = asyncio.run(
        _categorize(
            cfg, fake_aria2, "boot.img", "  New Platform  ", "device_image", "07_Metadata"
        )
    )
    target = sample_archive / "07_Metadata" / "New Platform" / "boot"
    assert result["platform"] == "New Platform"
    assert result["path"] == "07_Metadata/New Platform/boot"
    assert sidecar.read_meta(target)["platform"] == "New Platform"


def test_categorize_folder_preserves_unknown_meta_keys(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    folder = sample_archive / "_inbound" / "Curated"
    folder.mkdir()
    (folder / "content.bin").write_bytes(b"data")
    (folder / "meta.yaml").write_text(
        "schema: 1\ntitle: Old\ncustom_key: keep me\nnested:\n  a: 1\n",
        encoding="utf-8",
    )
    result = asyncio.run(
        _categorize(cfg, fake_aria2, "Curated", "Amiga", "roms", "04_RomsDirs")
    )
    target = sample_archive / "04_RomsDirs" / "Amiga" / "Curated"
    assert result["path"] == "04_RomsDirs/Amiga/Curated"
    meta = sidecar.read_meta(target)
    assert meta["title"] == "Curated" and meta["kind"] == "roms"
    assert meta["custom_key"] == "keep me" and meta["nested"] == {"a": 1}
    assert meta["source"]["url"] is None and meta["notes"] == ""


def test_categorize_image_and_other_file_packaging(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    result = asyncio.run(
        _categorize(
            cfg, fake_aria2, "boot.img", "MiSTer", "device_image", "11_Device_Images"
        )
    )
    target = sample_archive / "11_Device_Images" / "MiSTer" / "boot"
    assert result["packaging"] == "image" and result["title"] == "boot"
    assert (target / "boot.img").is_file()
    assert sidecar.read_meta(target)["packaging"] == "image"

    other = sample_archive / "_inbound" / "readme.txt"
    other.write_text("notes", encoding="utf-8")
    result = asyncio.run(
        _categorize(cfg, fake_aria2, "readme.txt", "DOS_WIN", "tool", "81_Misc_Emulators")
    )
    target = sample_archive / "81_Misc_Emulators" / "DOS_WIN" / "readme"
    assert result["packaging"] == "file"
    assert (target / "readme.txt").read_text(encoding="utf-8") == "notes"
    assert sidecar.read_meta(target)["packaging"] == "file"


def test_taxonomy_groups_include_software_groups():
    assert "51_BBS" in TAXONOMY_GROUPS
    assert "52_Sound" in TAXONOMY_GROUPS
    assert "53_Graphics" in TAXONOMY_GROUPS
    assert "54_Documentation" in TAXONOMY_GROUPS
    assert "55_Cheats" in TAXONOMY_GROUPS
    assert "56_Retro_Literature" in TAXONOMY_GROUPS
    assert "57_Novels" in TAXONOMY_GROUPS
    assert "58_Tools" in TAXONOMY_GROUPS
    assert "59_Sourcecode" in TAXONOMY_GROUPS
    assert "13_Device_Packs" in TAXONOMY_GROUPS
    assert "93_Retro_Toys" in TAXONOMY_GROUPS
    assert "94_Retro_Series" in TAXONOMY_GROUPS
    assert "book" in ENTRY_KINDS
    assert "documentation" in ENTRY_KINDS
    assert "82_System_Software" in TAXONOMY_GROUPS
    assert "83_Tools_PC_Games" in TAXONOMY_GROUPS
    assert "84_PC_Savegames" in TAXONOMY_GROUPS
    assert "85_PC_Mods" in TAXONOMY_GROUPS
    assert "86_3D_Print" in TAXONOMY_GROUPS
    assert "model" in ENTRY_KINDS
    assert "12_Device_Installations" in TAXONOMY_GROUPS
    assert "device_installation" in ENTRY_KINDS
    assert "device_pack" in ENTRY_KINDS
    assert "savegame" in ENTRY_KINDS


def test_categorize_5x_software_groups(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    for item, group in (
        ("bbs-tool.zip", "51_BBS"),
        ("sound-tool.zip", "52_Sound"),
        ("graphics-tool.zip", "53_Graphics"),
    ):
        source = sample_archive / "_inbound" / item
        source.write_bytes(b"data")
        result = asyncio.run(
            _categorize(cfg, fake_aria2, item, "Windows", "tool", group)
        )
        target = sample_archive / group / "Windows" / source.stem
        assert result["path"] == f"{group}/Windows/{source.stem}"
        assert result["kind"] == "tool"
        assert (target / item).read_bytes() == b"data"
        meta = sidecar.read_meta(target)
        assert meta["platform"] == "Windows" and meta["kind"] == "tool"


def test_categorize_retro_tools_and_sourcecode_groups(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    cases = (
        ("dopus.zip", "Amiga", "tool", "58_Tools"),
        ("demo-source.zip", "Atari ST", "other", "59_Sourcecode"),
    )
    for item, platform, kind, group in cases:
        source = sample_archive / "_inbound" / item
        source.write_bytes(b"content")
        result = asyncio.run(_categorize(cfg, fake_aria2, item, platform, kind, group))
        target = sample_archive / group / platform / source.stem
        assert result["path"] == f"{group}/{platform}/{source.stem}"
        assert result["kind"] == kind
        assert result["packaging"] == "archive"
        assert (target / item).is_file()
        meta = sidecar.read_meta(target)
        assert meta["platform"] == platform and meta["kind"] == kind


def test_categorize_documentation_group_and_kinds(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    for item, kind in (
        ("amiga-handbook.pdf", "documentation"),
        ("retro-computing-book.pdf", "book"),
    ):
        source = sample_archive / "_inbound" / item
        source.write_bytes(b"pdf")
        result = asyncio.run(
            _categorize(cfg, fake_aria2, item, "Amiga", kind, "54_Documentation")
        )
        target = sample_archive / "54_Documentation" / "Amiga" / source.stem
        assert result["path"] == f"54_Documentation/Amiga/{source.stem}"
        assert result["kind"] == kind and result["packaging"] == "file"
        assert (target / item).read_bytes() == b"pdf"
        meta = sidecar.read_meta(target)
        assert meta["platform"] == "Amiga" and meta["kind"] == kind


def test_categorize_cheats_group_and_kinds(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    for item, platform, kind in (
        ("xcess-cheats.html", "General", "documentation"),
        ("amiga-cheats.zip", "Amiga", "collection"),
    ):
        source = sample_archive / "_inbound" / item
        if item.endswith(".html"):
            source.write_text("<html>cheats</html>", encoding="utf-8")
        else:
            source.write_bytes(b"zipdata")
        result = asyncio.run(
            _categorize(cfg, fake_aria2, item, platform, kind, "55_Cheats")
        )
        target = sample_archive / "55_Cheats" / platform / source.stem
        assert result["path"] == f"55_Cheats/{platform}/{source.stem}"
        assert result["kind"] == kind
        assert result["packaging"] == ("file" if item.endswith(".html") else "archive")
        assert (target / item).is_file()
        meta = sidecar.read_meta(target)
        assert meta["platform"] == platform and meta["kind"] == kind


def test_categorize_retro_literature_and_novels_groups(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    cases = (
        ("retro-book.pdf", "General", "book", "56_Retro_Literature"),
        ("load-magazine.iso", "General", "magazine", "56_Retro_Literature"),
        ("novel.epub", "General", "book", "57_Novels"),
    )
    for item, platform, kind, group in cases:
        source = sample_archive / "_inbound" / item
        source.write_bytes(b"content")
        result = asyncio.run(_categorize(cfg, fake_aria2, item, platform, kind, group))
        target = sample_archive / group / platform / source.stem
        assert result["path"] == f"{group}/{platform}/{source.stem}"
        assert result["kind"] == kind
        assert result["packaging"] == ("image" if item.endswith(".iso") else "file")
        assert (target / item).is_file()
        meta = sidecar.read_meta(target)
        assert meta["platform"] == platform and meta["kind"] == kind


def test_categorize_retro_toys_direct_group(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    source = sample_archive / "_inbound" / "tomy.zip"
    source.write_bytes(b"zipdata")
    result = asyncio.run(
        _categorize(cfg, fake_aria2, "tomy.zip", "Tomy", "collection", "93_Retro_Toys")
    )
    target = sample_archive / "93_Retro_Toys" / "tomy"
    assert result["path"] == "93_Retro_Toys/tomy"
    assert result["kind"] == "collection"
    assert result["platform"] == "Tomy"
    assert (target / "tomy.zip").is_file()
    meta = sidecar.read_meta(target)
    assert meta["platform"] == "Tomy" and meta["kind"] == "collection"


def test_categorize_retro_series_direct_group(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    source = sample_archive / "_inbound" / "tripods.zip"
    source.write_bytes(b"zipdata")
    result = asyncio.run(
        _categorize(
            cfg, fake_aria2, "tripods.zip", "The Tripods", "collection", "94_Retro_Series"
        )
    )
    target = sample_archive / "94_Retro_Series" / "tripods"
    assert result["path"] == "94_Retro_Series/tripods"
    assert result["kind"] == "collection"
    assert result["platform"] == "The Tripods"
    assert (target / "tripods.zip").is_file()
    meta = sidecar.read_meta(target)
    assert meta["platform"] == "The Tripods" and meta["kind"] == "collection"


def test_categorize_device_packs_group_and_kind(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    source = sample_archive / "_inbound" / "aibo-pack.zip"
    source.write_bytes(b"pack")
    result = asyncio.run(
        _categorize(
            cfg,
            fake_aria2,
            "aibo-pack.zip",
            "AiBO",
            "device_pack",
            "13_Device_Packs",
            "AiBO",
        )
    )
    target = sample_archive / "13_Device_Packs" / "AiBO" / "aibo-pack"
    assert result["path"] == "13_Device_Packs/AiBO/aibo-pack"
    assert result["kind"] == "device_pack"
    assert result["platform"] == "AiBO"
    assert result["packaging"] == "archive"
    meta = sidecar.read_meta(target)
    assert meta["kind"] == "device_pack"
    assert meta["target_device"] == "AiBO"


def test_taxonomy_includes_media_group_and_kinds():
    assert "91_media" in TAXONOMY_GROUPS
    assert "music" in ENTRY_KINDS
    assert "video" in ENTRY_KINDS
    assert "podcast" in ENTRY_KINDS
    assert "92_Event_Photos" in TAXONOMY_GROUPS
    assert "photos" in ENTRY_KINDS


def test_categorize_podcast_media_type(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    source = sample_archive / "_inbound" / "episode.mp3"
    source.write_bytes(b"mp3")
    result = asyncio.run(
        _categorize(cfg, fake_aria2, "episode.mp3", "Podcasts", "podcast", "91_media")
    )
    target = sample_archive / "91_media" / "Podcasts" / "episode"
    assert result["path"] == "91_media/Podcasts/episode"
    assert result["kind"] == "podcast"
    assert result["platform"] == "Podcasts"
    assert result["packaging"] == "file"
    assert (target / "episode.mp3").read_bytes() == b"mp3"
    meta = sidecar.read_meta(target)
    assert meta["platform"] == "Podcasts" and meta["kind"] == "podcast"


def test_categorize_event_photos_group_and_kind(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    for folder, platform in (
        ("revision-2025", "Fairs"),
        ("retro-meetup-2025", "Meetups"),
    ):
        source = sample_archive / "_inbound" / folder
        source.mkdir()
        (source / "photo1.jpg").write_bytes(b"jpg1")
        (source / "photo2.jpg").write_bytes(b"jpg2")
        result = asyncio.run(
            _categorize(cfg, fake_aria2, folder, platform, "photos", "92_Event_Photos")
        )
        target = sample_archive / "92_Event_Photos" / platform / folder
        assert result["path"] == f"92_Event_Photos/{platform}/{folder}"
        assert result["kind"] == "photos" and result["packaging"] == "folder"
        assert (target / "photo1.jpg").read_bytes() == b"jpg1"
        assert (target / "photo2.jpg").read_bytes() == b"jpg2"
        meta = sidecar.read_meta(target)
        assert meta["platform"] == platform and meta["kind"] == "photos"


def test_categorize_savegame_group_and_kind(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    source = sample_archive / "_inbound" / "slot1.sav"
    source.write_bytes(b"save")
    result = asyncio.run(
        _categorize(cfg, fake_aria2, "slot1.sav", "Windows", "savegame", "84_PC_Savegames")
    )
    target = sample_archive / "84_PC_Savegames" / "Windows" / "slot1"
    assert result["path"] == "84_PC_Savegames/Windows/slot1"
    assert result["kind"] == "savegame" and result["packaging"] == "file"
    assert (target / "slot1.sav").read_bytes() == b"save"
    meta = sidecar.read_meta(target)
    assert meta["platform"] == "Windows" and meta["kind"] == "savegame"


def test_categorize_3d_print_group_directly_under_group(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    source = sample_archive / "_inbound" / "MiSTer-Console-Case"
    source.mkdir()
    (source / "case.stl").write_bytes(b"mesh")
    result = asyncio.run(
        _categorize(
            cfg,
            fake_aria2,
            "MiSTer-Console-Case",
            "MiSTer",
            "model",
            "86_3D_Print",
        )
    )
    target = sample_archive / "86_3D_Print" / "MiSTer-Console-Case"
    assert result["path"] == "86_3D_Print/MiSTer-Console-Case"
    assert result["kind"] == "model" and result["platform"] == "MiSTer"
    assert not (sample_archive / "86_3D_Print" / "MiSTer").exists()
    assert (target / "case.stl").read_bytes() == b"mesh"
    meta = sidecar.read_meta(target)
    assert meta["platform"] == "MiSTer" and meta["kind"] == "model"


def test_categorize_device_installation_uses_target_device_folder(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    source = sample_archive / "_inbound" / "FS-UAE"
    source.mkdir()
    (source / "config.ini").write_bytes(b"config")
    result = asyncio.run(
        _categorize(
            cfg,
            fake_aria2,
            "FS-UAE",
            "Amiga",
            "device_installation",
            "12_Device_Installations",
            target_device="  macOS  ",
        )
    )
    target = sample_archive / "12_Device_Installations" / "macOS" / "FS-UAE"
    assert result["path"] == "12_Device_Installations/macOS/FS-UAE"
    assert result["platform"] == "Amiga"
    assert result["target_device"] == "macOS"
    assert result["kind"] == "device_installation"
    assert result["packaging"] == "folder"
    assert (target / "config.ini").read_bytes() == b"config"
    meta = sidecar.read_meta(target)
    assert meta["kind"] == "device_installation"
    assert meta["platform"] == "Amiga"
    assert meta["target_device"] == "macOS"
    assert search.search_entries("FS-UAE", device="macOS")["total"] == 1


def test_categorize_device_installation_requires_target_device(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    source = sample_archive / "_inbound" / "MAME"
    source.mkdir()
    (source / "rom.zip").write_bytes(b"rom")
    with pytest.raises(InboundValidationError, match="target_device is required"):
        asyncio.run(
            _categorize(
                cfg,
                fake_aria2,
                "MAME",
                "Arcade",
                "device_installation",
                "12_Device_Installations",
            )
        )
    assert source.exists()
    assert not (sample_archive / "12_Device_Installations" / "macOS" / "MAME").exists()


def test_categorize_device_installation_rejects_bad_folder_segment(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    source = sample_archive / "_inbound" / "MAME"
    source.mkdir()
    (source / "rom.zip").write_bytes(b"rom")
    with pytest.raises(InboundValidationError):
        asyncio.run(
            _categorize(
                cfg,
                fake_aria2,
                "MAME",
                "Arcade",
                "device_installation",
                "12_Device_Installations",
                target_device="../escape",
            )
        )
    assert source.exists()


def test_categorize_media_kinds_and_group(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    audio = sample_archive / "_inbound" / "track.flac"
    audio.write_bytes(b"audio")
    result = asyncio.run(
        _categorize(cfg, fake_aria2, "track.flac", "Music", "music", "91_media")
    )
    target = sample_archive / "91_media" / "Music" / "track"
    assert result["path"] == "91_media/Music/track"
    assert result["kind"] == "music" and result["packaging"] == "file"
    assert not audio.exists()
    assert (target / "track.flac").read_bytes() == b"audio"
    meta = sidecar.read_meta(target)
    assert meta["platform"] == "Music" and meta["kind"] == "music"

    video = sample_archive / "_inbound" / "clip.mkv"
    video.write_bytes(b"video")
    result = asyncio.run(
        _categorize(cfg, fake_aria2, "clip.mkv", "Video", "video", "91_media")
    )
    target = sample_archive / "91_media" / "Video" / "clip"
    assert result["path"] == "91_media/Video/clip"
    assert result["kind"] == "video" and result["packaging"] == "file"
    assert (target / "clip.mkv").read_bytes() == b"video"
    assert sidecar.read_meta(target)["platform"] == "Video"

    screenshot = sample_archive / "_inbound" / "screenshot.jpg"
    screenshot.write_bytes(b"image")
    result = asyncio.run(
        _categorize(cfg, fake_aria2, "screenshot.jpg", "Pictures", "photos", "91_media")
    )
    target = sample_archive / "91_media" / "Pictures" / "screenshot"
    assert result["path"] == "91_media/Pictures/screenshot"
    assert result["kind"] == "photos" and result["packaging"] == "file"
    assert (target / "screenshot.jpg").read_bytes() == b"image"
    meta = sidecar.read_meta(target)
    assert meta["platform"] == "Pictures" and meta["kind"] == "photos"


def test_categorize_conflict_does_not_move_anything(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    source = sample_archive / "_inbound" / "lone.zip"
    original = source.read_bytes()
    target = sample_archive / "01_Collections" / "Amiga" / "lone"
    target.mkdir(parents=True)
    sentinel = target / "keep.txt"
    sentinel.write_text("existing", encoding="utf-8")
    with pytest.raises(InboundConflict, match="target already exists"):
        asyncio.run(
            _categorize(
                cfg, fake_aria2, "lone.zip", "Amiga", "collection", "01_Collections"
            )
        )
    assert source.read_bytes() == original
    assert sentinel.read_text(encoding="utf-8") == "existing"
    assert not (target / "meta.yaml").exists()
    with db.session_scope() as conn:
        assert conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("item", "platform", "kind", "group", "error"),
    [
        ("lone.zip", "../escape", "collection", "01_Collections", InboundValidationError),
        ("lone.zip", "GameCube/Wii", "collection", "01_Collections", InboundValidationError),
        ("lone.zip", "Amiga", "bogus", "01_Collections", InboundValidationError),
        ("lone.zip", "Amiga", "collection", "99_Other", InboundValidationError),
        ("lone.zip", "Amiga", "device_installation", "01_Collections", InboundValidationError),
        ("lone.zip", "Amiga", "emulator", "12_Device_Installations", InboundValidationError),
        ("missing.zip", "Amiga", "collection", "01_Collections", InboundNotFound),
        ("../lone.zip", "Amiga", "collection", "01_Collections", InboundValidationError),
        (".", "Amiga", "collection", "01_Collections", InboundValidationError),
    ],
)
def test_categorize_rejects_invalid_input(
    tmp_path, sample_archive, fake_aria2, item, platform, kind, group, error
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    with pytest.raises(error):
        asyncio.run(_categorize(cfg, fake_aria2, item, platform, kind, group))
    assert (sample_archive / "_inbound" / "lone.zip").exists()


def test_categorize_rejects_active_download(tmp_path, sample_archive, fake_aria2):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    _insert_job(cfg, "https://example.org/boot.img", status="running", gid="gid-active")
    fake_aria2.statuses["gid-active"] = {
        "gid": "gid-active",
        "status": "active",
        "totalLength": "100",
        "completedLength": "10",
        "dir": str(cfg.inbound_dir),
        "files": [{"path": str(cfg.inbound_dir / "boot.img")}],
    }
    with pytest.raises(InboundConflict, match="still being downloaded"):
        asyncio.run(
            _categorize(
                cfg, fake_aria2, "boot.img", "MiSTer", "device_image", "11_Device_Images"
            )
        )
    assert (sample_archive / "_inbound" / "boot.img").exists()
    assert not (sample_archive / "11_Device_Images" / "MiSTer" / "boot").exists()


def test_inbound_listing_and_categorize_skip_symlinks(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    outside = tmp_path / "outside.zip"
    outside.write_bytes(b"outside")
    link = sample_archive / "_inbound" / "link.zip"
    link.symlink_to(outside)
    items = asyncio.run(_list(cfg, fake_aria2))
    assert "link.zip" not in {item.name for item in items}
    with pytest.raises(InboundValidationError, match="symlinked"):
        asyncio.run(
            _categorize(cfg, fake_aria2, "link.zip", "Amiga", "collection", "01_Collections")
        )
    assert outside.read_bytes() == b"outside"


def test_categorize_rolls_back_when_meta_write_fails(
    tmp_path, sample_archive, fake_aria2, monkeypatch
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    source = sample_archive / "_inbound" / "lone.zip"
    original = source.read_bytes()

    def fail_update(folder, fields):
        raise sidecar.SidecarError("disk full")

    monkeypatch.setattr(inbound, "update_meta", fail_update)
    with pytest.raises(InboundError, match="meta.yaml"):
        asyncio.run(
            _categorize(
                cfg, fake_aria2, "lone.zip", "Amiga", "collection", "01_Collections"
            )
        )
    assert source.read_bytes() == original
    assert not (sample_archive / "01_Collections" / "Amiga" / "lone").exists()


def test_categorize_does_not_derive_target_device_for_device_images(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)

    result = asyncio.run(
        _categorize(
            cfg, fake_aria2, "boot.img", "MiSTer", "device_image", "11_Device_Images"
        )
    )
    target = sample_archive / "11_Device_Images" / "MiSTer" / "boot"
    assert result["target_device"] is None
    assert sidecar.read_meta(target)["target_device"] is None


def test_categorize_target_device_override_is_canonicalized(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    with db.session_scope() as conn:
        conn.execute(
            "INSERT INTO entries (path, folder_name, title, kind, platform, target_device) "
            "VALUES ('11_Device_Images/MiSTer/Existing', 'Existing', 'Existing', "
            "'device_image', 'MiSTer', 'MiSTer')"
        )
    result = asyncio.run(
        _categorize(
            cfg,
            fake_aria2,
            "boot.img",
            "Pi400",
            "device_image",
            "11_Device_Images",
            target_device="  mister  ",
        )
    )
    target = sample_archive / "11_Device_Images" / "Pi400" / "boot"
    assert result["target_device"] == "MiSTer"
    assert sidecar.read_meta(target)["target_device"] == "MiSTer"


@pytest.mark.parametrize(
    "bad_device", ["x" * 101, "bad\x00device", "bad\ndevice"]
)
def test_categorize_rejects_invalid_target_device(
    tmp_path, sample_archive, fake_aria2, bad_device
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    source = sample_archive / "_inbound" / "boot.img"
    with pytest.raises(InboundValidationError, match="target device"):
        asyncio.run(
            _categorize(
                cfg,
                fake_aria2,
                "boot.img",
                "MiSTer",
                "device_image",
                "11_Device_Images",
                target_device=bad_device,
            )
        )
    assert source.exists()
    assert not (sample_archive / "11_Device_Images" / "MiSTer" / "boot").exists()


def test_categorize_keeps_source_job_guide_url_without_text(
    tmp_path, sample_archive, fake_aria2
):
    cfg = _cfg(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    guide_url = "https://guides.example/guides/getting-started/"
    _insert_job(
        cfg,
        "https://example.org/lone.zip",
        files=("lone.zip",),
        guide_url=guide_url,
    )
    result = asyncio.run(
        _categorize(cfg, fake_aria2, "lone.zip", "Amiga", "collection", "01_Collections")
    )
    assert result["guide_url"] == guide_url
    target = sample_archive / "01_Collections" / "Amiga" / "lone"
    meta = sidecar.read_meta(target)
    assert meta["getting_started"]["url"] == guide_url
    assert meta["getting_started"]["file"] is None
    with db.session_scope() as conn:
        row = conn.execute(
            "SELECT has_guide FROM entries WHERE path = '01_Collections/Amiga/lone'"
        ).fetchone()
    assert row["has_guide"] == 0
