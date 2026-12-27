# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest
from pydantic import ValidationError

from app import backfill, db, entries, locations, scanner, search, sidecar
from app.config import Settings
from app.entries import EntryValidationError
from app.inbound import InboundValidationError, categorize_item
from app.jobqueue import JobQueue


def _settings(tmp_path: Path, *, cloud: bool = True) -> Settings:
    local = tmp_path / "archive"
    local.mkdir(parents=True)
    cloud_root = tmp_path / "Dropbox" / "RetroArchive"
    if cloud:
        cloud_root.mkdir(parents=True)
    return Settings(
        archive_root=local,
        cloud_root=cloud_root if cloud else None,
        config_dir=tmp_path / "config",
    )


def _write_entry(root: Path, relative: str, meta: str, files: dict[str, bytes] | None = None) -> Path:
    folder = root / relative
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "meta.yaml").write_text(meta, encoding="utf-8")
    for name, content in (files or {}).items():
        (folder / name).write_bytes(content)
    return folder


def test_cloud_root_configuration_and_locations(tmp_path, clean_env):
    assert Settings().cloud_root is None
    clean_env.setenv("ARCHIVE_ROOT", str(tmp_path / "archive"))
    clean_env.setenv("ARCHIVE_CLOUD_ROOT", str(tmp_path / "Dropbox" / "RetroArchive"))
    cfg = Settings()
    assert cfg.cloud_root == tmp_path / "Dropbox" / "RetroArchive"
    assert [(item.id, item.label) for item in locations.configured_locations(cfg)] == [
        ("local", "Local"),
        ("cloud", "Cloud"),
    ]
    assert locations.root_for(cfg, "") == cfg.archive_root
    assert locations.root_for(cfg, "cloud") == cfg.cloud_root
    with pytest.raises(locations.LocationError):
        locations.root_for(cfg, "dropbox")
    clean_env.delenv("ARCHIVE_CLOUD_ROOT")
    no_cloud = Settings(archive_root=tmp_path / "archive", config_dir=tmp_path / "config")
    with pytest.raises(locations.LocationError):
        locations.root_for(no_cloud, "cloud")


def test_cloud_root_rejects_same_and_nested_paths(tmp_path, clean_env):
    with pytest.raises(ValidationError):
        Settings(
            archive_root=tmp_path / "archive",
            cloud_root=tmp_path / "archive",
            config_dir=tmp_path / "config",
        )
    with pytest.raises(ValidationError):
        Settings(
            archive_root=tmp_path / "archive",
            cloud_root=tmp_path / "archive" / "cloud",
            config_dir=tmp_path / "config",
        )
    with pytest.raises(ValidationError):
        Settings(
            archive_root=tmp_path / "archive" / "local",
            cloud_root=tmp_path / "archive",
            config_dir=tmp_path / "config",
        )


def test_schema_v11_migrates_entries_and_allows_same_path_per_location(tmp_path):
    path = tmp_path / "archive.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute("INSERT INTO schema_meta (key, value) VALUES ('schema_version', '10')")
    for version in (2, 3, 4, 5, 6, 7, 8, 9, 10):
        for statement in db.MIGRATIONS[version]:
            conn.execute(statement)
    cur = conn.execute(
        "INSERT INTO entries (path, folder_name, title, kind, platform) "
        "VALUES ('01_Collections/Amiga/One', 'One', 'One', 'collection', 'Amiga')"
    )
    conn.execute("INSERT INTO entries_fts (rowid, title) VALUES (?, 'One')", (cur.lastrowid,))
    conn.commit()
    conn.close()

    db.init_db(path)
    with db.session_scope() as conn:
        version = conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()["value"]
        row = conn.execute("SELECT location, path, no_usb FROM entries").fetchone()
        conn.execute(
            "INSERT INTO entries (location, path, folder_name, title) "
            "VALUES ('cloud', '01_Collections/Amiga/One', 'One', 'One')"
        )
    assert version == "12"
    assert (row["location"], row["path"]) == ("local", "01_Collections/Amiga/One")
    assert row["no_usb"] == 0
    with pytest.raises(sqlite3.IntegrityError):
        with db.session_scope() as conn:
            conn.execute(
                "INSERT INTO entries (location, path, folder_name, title) "
                "VALUES ('cloud', '01_Collections/Amiga/One', 'One', 'One')"
            )


def test_scanner_indexes_both_roots_and_marks_conflicts(tmp_path):
    cfg = _settings(tmp_path)
    _write_entry(
        cfg.archive_root,
        "01_Collections/Amiga/Same",
        "schema: 1\ntitle: Same Local\nkind: collection\nplatform: Amiga\n",
    )
    _write_entry(
        cfg.archive_root,
        "02_Games/Dreamcast/LocalGame",
        "schema: 1\ntitle: Local Game\nkind: game\nplatform: Dreamcast\nno_usb: true\n",
    )
    _write_entry(
        cfg.cloud_root,
        "01_Collections/Amiga/Same",
        "schema: 1\ntitle: Same Cloud\nkind: collection\nplatform: Amiga\n",
    )
    _write_entry(
        cfg.cloud_root,
        "11_Device_Images/MiSTer/CloudImage",
        "schema: 1\ntitle: Cloud Image\nkind: device_image\nplatform: MiSTer\n",
    )
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(cfg) == 4

    items = search.search_entries()["items"]
    by_title = {item["title"]: item for item in items}
    assert set(by_title) == {"Same Local", "Same Cloud", "Local Game", "Cloud Image"}
    assert by_title["Same Local"]["location"] == "local"
    assert by_title["Same Local"]["conflict"] is True
    assert by_title["Same Cloud"]["location"] == "cloud"
    assert by_title["Same Cloud"]["conflict"] is True
    assert by_title["Local Game"]["conflict"] is False

    cloud_items = search.search_entries(location="cloud")["items"]
    assert {item["title"] for item in cloud_items} == {"Same Cloud", "Cloud Image"}
    local_items = search.search_entries(location="local")["items"]
    assert {item["title"] for item in local_items} == {"Same Local", "Local Game"}
    assert search.conflict_paths() == [
        {"path": "01_Collections/Amiga/Same", "locations": ["cloud", "local"]}
    ]
    assert search.has_conflict("local", "01_Collections/Amiga/Same") is True
    assert search.has_conflict("local", "02_Games/Dreamcast/LocalGame") is False

    groups = search.archive_groups()
    amiga = next(item for item in groups if item["group"] == "01_Collections")
    assert amiga["entry_count"] == 2
    cloud_groups = search.archive_groups(location="cloud")
    assert {item["group"] for item in cloud_groups} == {
        "01_Collections",
        "11_Device_Images",
    }
    assert {
        item["group"] for item in search.archive_groups(location="local", no_usb=False)
    } == {"01_Collections"}
    assert {
        item["group"] for item in search.archive_groups(location="local", no_usb=True)
    } == {"02_Games"}
    assert {
        item["group"] for item in search.archive_groups(location="cloud", no_usb=False)
    } == {"01_Collections", "11_Device_Images"}
    archived = search.archive_entries(location="cloud")
    assert {item["title"] for item in archived["items"]} == {"Same Cloud", "Cloud Image"}


def test_rebuild_keeps_rows_for_unavailable_cloud_root(tmp_path):
    cfg = _settings(tmp_path)
    _write_entry(
        cfg.archive_root,
        "01_Collections/Amiga/Local",
        "schema: 1\ntitle: Local\nkind: collection\nplatform: Amiga\n",
    )
    _write_entry(
        cfg.cloud_root,
        "02_Games/Dreamcast/Cloud",
        "schema: 1\ntitle: Cloud\nkind: game\nplatform: Dreamcast\n",
    )
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(cfg) == 2
    moved_cloud = tmp_path / "Dropbox" / "RetroArchive-offline"
    cfg.cloud_root.rename(moved_cloud)
    issues: list[dict[str, str]] = []
    assert scanner.rebuild_index(cfg, issues) == 1
    assert "cloud:" in issues[0]["path"]
    assert {item["title"] for item in search.search_entries()["items"]} == {"Local", "Cloud"}


def _insert_job_for_category(relative: str, location: str = "local") -> None:
    with db.session_scope() as conn:
        conn.execute(
            "INSERT INTO jobs (url, status, created_at, category_status, category_path, "
            "category_location) VALUES (?, 'done', '2026-01-01T00:00:00Z', 'done', ?, ?)",
            (f"https://example.org/{relative}", relative, location),
        )


def test_move_entry_between_locations_updates_filesystem_and_index(tmp_path):
    cfg = _settings(tmp_path)
    relative = "01_Collections/Amiga/Mover"
    folder = _write_entry(
        cfg.archive_root,
        relative,
        "schema: 1\ntitle: Mover\nkind: collection\nplatform: Amiga\ncustom_key: keep\n",
        {"disk.hdf": b"payload"},
    )
    before_meta = (folder / "meta.yaml").read_bytes()
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(cfg) == 1
    _insert_job_for_category(relative)

    moved = entries.move_entry(cfg, "local", relative, "cloud")
    assert moved["location"] == "cloud"
    assert moved["path"] == relative
    assert not (cfg.archive_root / relative).exists()
    target = cfg.cloud_root / relative
    assert (target / "disk.hdf").read_bytes() == b"payload"
    assert (target / "meta.yaml").read_bytes() == before_meta
    indexed = search.search_entries()["items"]
    assert len(indexed) == 1
    assert (indexed[0]["location"], indexed[0]["path"]) == ("cloud", relative)
    with db.session_scope() as conn:
        job = conn.execute("SELECT category_location, category_path FROM jobs").fetchone()
    assert (job["category_location"], job["category_path"]) == ("cloud", relative)

    back = entries.move_entry(cfg, "cloud", relative, "local")
    assert back["location"] == "local"
    assert (cfg.archive_root / relative / "disk.hdf").read_bytes() == b"payload"
    assert not target.exists()
    assert search.search_entries()["items"][0]["location"] == "local"


def test_move_entry_rejects_conflicts_and_same_location(tmp_path):
    cfg = _settings(tmp_path)
    relative = "01_Collections/Amiga/Mover"
    _write_entry(
        cfg.archive_root,
        relative,
        "schema: 1\ntitle: Local Mover\nkind: collection\nplatform: Amiga\n",
        {"local.txt": b"local"},
    )
    _write_entry(
        cfg.cloud_root,
        relative,
        "schema: 1\ntitle: Cloud Mover\nkind: collection\nplatform: Amiga\n",
        {"cloud.txt": b"cloud"},
    )
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(cfg) == 2

    with pytest.raises(EntryValidationError, match="target already exists"):
        entries.move_entry(cfg, "local", relative, "cloud")
    with pytest.raises(EntryValidationError, match="must differ"):
        entries.move_entry(cfg, "local", relative, "local")
    assert (cfg.archive_root / relative / "local.txt").read_bytes() == b"local"
    assert (cfg.cloud_root / relative / "cloud.txt").read_bytes() == b"cloud"
    assert {item["location"] for item in search.search_entries()["items"]} == {
        "local",
        "cloud",
    }


def test_move_entry_rejects_unconfigured_cloud(tmp_path):
    cfg = _settings(tmp_path, cloud=False)
    relative = "01_Collections/Amiga/Mover"
    _write_entry(
        cfg.archive_root,
        relative,
        "schema: 1\ntitle: Mover\nkind: collection\nplatform: Amiga\n",
    )
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(cfg) == 1
    with pytest.raises(EntryValidationError, match="not configured"):
        entries.move_entry(cfg, "local", relative, "cloud")
    assert (cfg.archive_root / relative).is_dir()


def test_backfill_preview_and_apply_across_locations(tmp_path):
    cfg = _settings(tmp_path)
    local_folder = _write_entry(
        cfg.archive_root,
        "11_Device_Images/Amiga/LocalImage",
        "schema: 1\ntitle: Local Image\nkind: device_image\nplatform: Amiga\n",
    )
    cloud_folder = _write_entry(
        cfg.cloud_root,
        "11_Device_Images/MiSTer/CloudImage",
        "schema: 1\ntitle: Cloud Image\nkind: device_image\nplatform: MiSTer\n",
    )
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(cfg) == 2
    preview = backfill.preview_device_backfill(cfg)
    assert preview["available"] is True
    assert {(item["location"], item["path"]) for item in preview["items"]} == {
        ("local", "11_Device_Images/Amiga/LocalImage"),
        ("cloud", "11_Device_Images/MiSTer/CloudImage"),
    }
    result = backfill.apply_device_backfill(
        cfg,
        [
            {
                "location": "local",
                "path": "11_Device_Images/Amiga/LocalImage",
                "device": "The A1200",
            },
            {
                "location": "cloud",
                "path": "11_Device_Images/MiSTer/CloudImage",
                "device": "MiSTer",
            },
        ],
    )
    assert result["failed"] == []
    assert {
        (item["location"], item["path"], item["device"]) for item in result["applied"]
    } == {
        ("local", "11_Device_Images/Amiga/LocalImage", "The A1200"),
        ("cloud", "11_Device_Images/MiSTer/CloudImage", "MiSTer"),
    }
    assert sidecar.read_meta(local_folder)["target_device"] == "The A1200"
    assert sidecar.read_meta(cloud_folder)["target_device"] == "MiSTer"
    assert search.search_entries(location="cloud", device="MiSTer")["total"] == 1


def test_categorize_inbound_into_cloud_location(tmp_path, fake_aria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    inbound_dir = cfg.archive_root / "_inbound"
    inbound_dir.mkdir()
    item = inbound_dir / "lone.zip"
    item.write_bytes(b"PK\x03\x04data")

    async def run():
        client = fake_aria2.client()
        try:
            return await categorize_item(
                cfg,
                client,
                "lone.zip",
                "Amiga",
                "collection",
                "01_Collections",
                location="cloud",
            )
        finally:
            await client.aclose()

    result = asyncio.run(run())
    assert result["location"] == "cloud"
    target = cfg.cloud_root / "01_Collections" / "Amiga" / "lone"
    assert target.is_dir()
    assert (target / "lone.zip").read_bytes() == b"PK\x03\x04data"
    assert not item.exists()
    index = search.search_entries(location="cloud")["items"]
    assert [(entry["path"], entry["location"]) for entry in index] == [
        ("01_Collections/Amiga/lone", "cloud")
    ]

    inbound_dir.mkdir(exist_ok=True)
    (inbound_dir / "second.zip").write_bytes(b"data2")

    async def invalid():
        client = fake_aria2.client()
        try:
            await categorize_item(
                cfg,
                client,
                "second.zip",
                "Amiga",
                "collection",
                "01_Collections",
                location="unknown",
            )
        finally:
            await client.aclose()

    with pytest.raises(InboundValidationError):
        asyncio.run(invalid())
    assert (inbound_dir / "second.zip").exists()


def test_job_queue_stores_location_and_requires_configuration(tmp_path, fake_aria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    client = fake_aria2.client()
    queue = JobQueue(cfg, client)
    job, created = queue.enqueue(
        "https://example.org/cloud.zip",
        title="Cloud",
        platform="Amiga",
        kind="collection",
        group="01_Collections",
        location="cloud",
    )
    assert created is True
    assert job["category_location"] == "cloud"
    with db.session_scope() as conn:
        conn.execute("UPDATE jobs SET status = 'failed' WHERE id = ?", (job["id"],))
    retried = queue.retry(job["id"])
    assert retried["category_location"] == "cloud"
    with pytest.raises(Exception):
        queue.enqueue(
            "https://example.org/bad.zip",
            platform="Amiga",
            kind="collection",
            group="01_Collections",
            location="other",
        )
    with pytest.raises(Exception):
        queue.enqueue("https://example.org/plain.zip", location="cloud")

    no_cloud = _settings(tmp_path / "nocloud", cloud=False)
    no_cloud.archive_root.mkdir(parents=True, exist_ok=True)
    db.init_db(no_cloud.db_path)
    queue2 = JobQueue(no_cloud, fake_aria2.client())
    with pytest.raises(Exception):
        queue2.enqueue(
            "https://example.org/nocloud.zip",
            platform="Amiga",
            kind="collection",
            group="01_Collections",
            location="cloud",
        )

def test_auto_categorization_moves_download_into_cloud(tmp_path, fake_aria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    source = cfg.archive_root / "_inbound"
    source.mkdir()
    downloaded = source / "cloud.zip"
    downloaded.write_bytes(b"PK\x03\x04cloud")
    fake_aria2.script(
        "gid-1",
        {
            "gid": "gid-1",
            "status": "complete",
            "totalLength": "100",
            "completedLength": "100",
            "dir": str(source),
            "files": [{"path": str(downloaded)}],
        },
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            _job, created = queue.enqueue(
                "https://example.org/cloud.zip",
                title="Cloud Auto",
                platform="Amiga",
                kind="collection",
                group="01_Collections",
                location="cloud",
            )
            assert created is True
            assert await queue.process_one() is True
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    done = asyncio.run(scenario())
    assert done["status"] == "done" and done["category_status"] == "done"
    assert done["category_location"] == "cloud"
    assert done["category_path"] == "01_Collections/Amiga/cloud"
    target = cfg.cloud_root / "01_Collections" / "Amiga" / "cloud"
    assert (target / "cloud.zip").read_bytes() == b"PK\x03\x04cloud"
    assert not (cfg.archive_root / "01_Collections").exists()
    row = search.search_entries(location="cloud")["items"][0]
    assert row["location"] == "cloud" and row["title"] == "Cloud Auto"
