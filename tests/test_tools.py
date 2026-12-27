# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.tools import MANAGED_TOOLS, OBSOLETE_TOOLS, TOOLS_DIR_NAME, sync_tools

SOURCE = Path(__file__).resolve().parent.parent / "scripts"


def test_sync_tools_creates_directory_and_copies_bundled_scripts(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()

    updated = sync_tools(archive, SOURCE)

    assert sorted(updated) == sorted(MANAGED_TOOLS)
    tools_dir = archive / TOOLS_DIR_NAME
    for name in MANAGED_TOOLS:
        assert (tools_dir / name).read_bytes() == (SOURCE / name).read_bytes()


def test_sync_tools_is_idempotent_and_preserves_other_files(tmp_path):
    archive = tmp_path / "archive"
    tools_dir = archive / TOOLS_DIR_NAME
    tools_dir.mkdir(parents=True)
    custom = tools_dir / "custom.txt"
    custom.write_text("keep me", encoding="utf-8")

    assert sync_tools(archive, SOURCE)
    assert sync_tools(archive, SOURCE) == []
    assert custom.read_text(encoding="utf-8") == "keep me"
    assert sorted(path.name for path in tools_dir.iterdir()) == sorted(
        ["custom.txt", *MANAGED_TOOLS]
    )


def test_sync_tools_overwrites_changed_managed_file(tmp_path):
    archive = tmp_path / "archive"
    tools_dir = archive / TOOLS_DIR_NAME
    tools_dir.mkdir(parents=True)
    target = tools_dir / "usb-mirror.ps1"
    target.write_text("stale local copy", encoding="utf-8")
    custom = tools_dir / "custom.txt"
    custom.write_text("keep me", encoding="utf-8")

    updated = sync_tools(archive, SOURCE)

    assert updated == list(MANAGED_TOOLS)
    assert target.read_bytes() == (SOURCE / "usb-mirror.ps1").read_bytes()
    assert custom.read_text(encoding="utf-8") == "keep me"
    assert not list(tools_dir.glob("*.tmp"))


def test_sync_tools_skips_symlinked_tools_directory(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (archive / TOOLS_DIR_NAME).symlink_to(outside, target_is_directory=True)

    assert sync_tools(archive, SOURCE) == []
    assert list(outside.iterdir()) == []


def test_sync_tools_skips_symlinked_and_non_file_destinations(tmp_path):
    archive = tmp_path / "archive"
    tools_dir = archive / TOOLS_DIR_NAME
    tools_dir.mkdir(parents=True)
    outside = tmp_path / "outside.ps1"
    outside.write_text("outside", encoding="utf-8")
    for name in MANAGED_TOOLS:
        destination = tools_dir / name
        if name.endswith(".ps1"):
            destination.symlink_to(outside)
        else:
            destination.mkdir()

    updated = sync_tools(archive, SOURCE)

    assert updated == []
    assert outside.read_text(encoding="utf-8") == "outside"
    assert (tools_dir / "usb-mirror.ps1").is_symlink()
    for name in MANAGED_TOOLS:
        if name.endswith(".cmd"):
            assert (tools_dir / name).is_dir()


def test_sync_tools_handles_missing_source_without_raising(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()

    assert sync_tools(archive, tmp_path / "missing-source") == []
    assert (archive / TOOLS_DIR_NAME).is_dir()


def test_lifespan_synchronizes_tools(cfg):
    with TestClient(create_app(cfg, start_background=False)) as client:
        assert client.get("/healthz").status_code == 200
    for name in MANAGED_TOOLS:
        assert (cfg.archive_root / TOOLS_DIR_NAME / name).read_bytes() == (
            SOURCE / name
        ).read_bytes()


def test_lifespan_survives_tool_sync_failure(cfg, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("sync failed")

    monkeypatch.setattr("app.main.tools.sync_tools", fail)
    with TestClient(create_app(cfg, start_background=False)) as client:
        assert client.get("/healthz").status_code == 200

def test_sync_tools_removes_obsolete_managed_launchers(tmp_path):
    archive = tmp_path / "archive"
    tools_dir = archive / TOOLS_DIR_NAME
    tools_dir.mkdir(parents=True)
    for name in OBSOLETE_TOOLS:
        (tools_dir / name).write_text("obsolete", encoding="utf-8")
    custom = tools_dir / "custom.txt"
    custom.write_text("keep me", encoding="utf-8")

    updated = sync_tools(archive, SOURCE)

    assert sorted(updated) == sorted(MANAGED_TOOLS)
    for name in OBSOLETE_TOOLS:
        assert not (tools_dir / name).exists()
    assert custom.read_text(encoding="utf-8") == "keep me"
    for name in MANAGED_TOOLS:
        assert (tools_dir / name).read_bytes() == (SOURCE / name).read_bytes()


def test_sync_tools_syncs_managed_files_to_extra_roots_and_preserves_custom_files(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    cloud = tmp_path / "cloud"
    cloud.mkdir()
    local_custom = archive / TOOLS_DIR_NAME / "custom-local.txt"
    local_custom.parent.mkdir(parents=True)
    local_custom.write_text("local keep", encoding="utf-8")
    cloud_custom = cloud / TOOLS_DIR_NAME / "custom-cloud.txt"
    cloud_custom.parent.mkdir(parents=True)
    cloud_custom.write_text("cloud keep", encoding="utf-8")

    updated = sync_tools(archive, SOURCE, extra_roots=[cloud])

    assert sorted(updated) == sorted(MANAGED_TOOLS)
    for root in (archive, cloud):
        for name in MANAGED_TOOLS:
            assert (root / TOOLS_DIR_NAME / name).read_bytes() == (SOURCE / name).read_bytes()
    assert local_custom.read_text(encoding="utf-8") == "local keep"
    assert cloud_custom.read_text(encoding="utf-8") == "cloud keep"
    assert sync_tools(archive, SOURCE, extra_roots=[cloud]) == []


def test_sync_tools_skips_unavailable_extra_root_without_creating_it(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    cloud = tmp_path / "missing-cloud"

    updated = sync_tools(archive, SOURCE, extra_roots=[cloud])

    assert sorted(updated) == sorted(MANAGED_TOOLS)
    assert (archive / TOOLS_DIR_NAME).is_dir()
    assert not cloud.exists()


def test_sync_tools_skips_symlinked_cloud_tools_but_updates_local(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    cloud = tmp_path / "cloud"
    cloud.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (cloud / TOOLS_DIR_NAME).symlink_to(outside, target_is_directory=True)

    updated = sync_tools(archive, SOURCE, extra_roots=[cloud])

    assert sorted(updated) == sorted(MANAGED_TOOLS)
    assert list(outside.iterdir()) == []
    assert (archive / TOOLS_DIR_NAME).is_dir()


def test_lifespan_synchronizes_tools_to_local_and_cloud(tmp_path, clean_env):
    cloud = tmp_path / "cloud"
    cloud.mkdir()
    cfg = Settings(
        archive_root=tmp_path / "archive",
        cloud_root=cloud,
        config_dir=tmp_path / "config",
        backup_dir=tmp_path / "backup",
    )

    with TestClient(create_app(cfg, start_background=False)) as client:
        assert client.get("/healthz").status_code == 200

    for root in (cfg.archive_root, cloud):
        for name in MANAGED_TOOLS:
            assert (root / TOOLS_DIR_NAME / name).read_bytes() == (SOURCE / name).read_bytes()
