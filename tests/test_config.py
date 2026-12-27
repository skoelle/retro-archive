# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.config import Settings, ensure_dirs, ensure_inbound_dir


def test_defaults(clean_env):
    cfg = Settings()
    assert cfg.archive_root == Path("/archive")
    assert cfg.config_dir == Path("/config")
    assert cfg.backup_dir == Path("/backup")
    assert cfg.backup_keep == 7
    assert cfg.aria2_rpc_url == "http://aria2:6800/jsonrpc"
    assert cfg.aria2_secret == ""
    assert cfg.healthcheck_url == ""
    assert cfg.puid == 1000
    assert cfg.pgid == 1000
    assert cfg.tz == "Europe/Berlin"
    assert cfg.log_level == "INFO"
    assert cfg.app_commit == "dev"
    assert cfg.app_build_time == ""


def test_env_overrides(tmp_path, clean_env):
    clean_env.setenv("ARCHIVE_ROOT", str(tmp_path / "archive"))
    clean_env.setenv("CONFIG_DIR", str(tmp_path / "config"))
    clean_env.setenv("BACKUP_DIR", str(tmp_path / "backup"))
    clean_env.setenv("BACKUP_KEEP", "3")
    clean_env.setenv("PUID", "1234")
    clean_env.setenv("PGID", "1235")
    clean_env.setenv("TZ", "UTC")
    clean_env.setenv("APP_COMMIT", "0123456789abcdef")
    clean_env.setenv("APP_BUILD_TIME", "2026-12-26T21:39:34Z")
    cfg = Settings()
    assert cfg.archive_root == tmp_path / "archive"
    assert cfg.config_dir == tmp_path / "config"
    assert cfg.backup_dir == tmp_path / "backup"
    assert cfg.backup_keep == 3
    assert cfg.puid == 1234
    assert cfg.pgid == 1235
    assert cfg.tz == "UTC"
    assert cfg.app_commit == "0123456789abcdef"
    assert cfg.app_build_time == "2026-12-26T21:39:34Z"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"tz": "Not/AZone"},
        {"puid": -1},
        {"pgid": -1},
        {"backup_keep": -1},
        {"backup_dir": ""},
        {"backup_dir": "   "},
    ],
)
def test_invalid_values(clean_env, kwargs):
    with pytest.raises(ValidationError):
        Settings(**kwargs)


def test_backup_dir_accepts_path_and_zero_keep(tmp_path, clean_env):
    cfg = Settings(backup_dir=tmp_path / "backups", backup_keep=0)
    assert cfg.backup_dir == tmp_path / "backups"
    assert cfg.backup_keep == 0


def test_backup_dir_rejects_overlapping_roots(tmp_path, clean_env):
    archive = tmp_path / "archive"
    config = tmp_path / "config"
    backup = tmp_path / "backup"
    cloud = tmp_path / "cloud"
    invalid = [
        {"archive_root": backup, "config_dir": config, "backup_dir": backup},
        {"archive_root": archive, "config_dir": config, "backup_dir": archive / "nested"},
        {"archive_root": backup / "archive", "config_dir": config, "backup_dir": backup},
        {"archive_root": archive, "config_dir": backup, "backup_dir": backup},
        {"archive_root": archive, "config_dir": config, "backup_dir": config / "nested"},
        {"archive_root": archive, "config_dir": backup / "config", "backup_dir": backup},
        {"archive_root": archive, "config_dir": config, "cloud_root": backup, "backup_dir": backup},
        {"archive_root": archive, "config_dir": config, "cloud_root": cloud, "backup_dir": cloud / "nested"},
        {
            "archive_root": archive,
            "config_dir": config,
            "cloud_root": backup / "cloud",
            "backup_dir": backup,
        },
    ]
    for kwargs in invalid:
        with pytest.raises(ValidationError):
            Settings(**kwargs)
    valid = Settings(
        archive_root=archive,
        config_dir=config,
        cloud_root=cloud,
        backup_dir=backup,
    )
    assert valid.backup_dir == backup


def test_derived_paths(tmp_path, clean_env):
    cfg = Settings(archive_root=tmp_path / "archive", config_dir=tmp_path / "config")
    assert cfg.db_path == tmp_path / "config" / "archive.db"
    assert cfg.logs_dir == tmp_path / "config" / "logs"
    assert cfg.inbound_dir == tmp_path / "archive" / "_inbound"
    assert cfg.tzinfo == ZoneInfo("Europe/Berlin")


def test_ensure_dirs_and_writable(tmp_path, clean_env):
    cfg = Settings(archive_root=tmp_path / "archive", config_dir=tmp_path / "config")
    ensure_dirs(cfg)
    assert cfg.config_dir.is_dir()
    assert cfg.logs_dir.is_dir()
    assert cfg.archive_root.is_dir()
    assert cfg.inbound_dir.is_dir()
    assert cfg.archive_writable() is True


def test_archive_not_writable(tmp_path, clean_env):
    blocked = tmp_path / "blocked"
    blocked.write_text("file", encoding="utf-8")
    cfg = Settings(archive_root=blocked, config_dir=tmp_path / "config")
    assert cfg.archive_writable() is False


def test_ensure_inbound_dir_creates_on_demand_and_handles_failure(tmp_path, clean_env):
    cfg = Settings(archive_root=tmp_path / "archive", config_dir=tmp_path / "config")
    assert ensure_inbound_dir(cfg) is True
    assert cfg.inbound_dir.is_dir()
    cfg.inbound_dir.rmdir()
    assert ensure_inbound_dir(cfg) is True
    assert cfg.inbound_dir.is_dir()

    blocked = tmp_path / "blocked"
    blocked.write_text("file", encoding="utf-8")
    bad = Settings(archive_root=blocked, config_dir=tmp_path / "config")
    assert ensure_inbound_dir(bad) is False
