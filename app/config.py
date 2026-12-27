# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Settings loaded from environment variables."""
from __future__ import annotations

import logging
import os
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

log = logging.getLogger(__name__)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", case_sensitive=False, populate_by_name=True
    )

    archive_root: Path = Path("/archive")
    cloud_root: Path | None = Field(
        default=None, validation_alias=AliasChoices("ARCHIVE_CLOUD_ROOT", "cloud_root")
    )
    config_dir: Path = Path("/config")
    backup_dir: Path = Path("/backup")
    backup_keep: int = 7
    aria2_rpc_url: str = "http://aria2:6800/jsonrpc"
    aria2_secret: str = ""
    healthcheck_url: str = ""
    puid: int = 1000
    pgid: int = 1000
    tz: str = "Europe/Berlin"
    log_level: str = "INFO"
    app_commit: str = "dev"
    app_build_time: str = ""

    @field_validator("cloud_root", mode="before")
    @classmethod
    def _check_cloud_root(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("backup_dir", mode="before")
    @classmethod
    def _check_backup_dir(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            raise ValueError("BACKUP_DIR must not be empty")
        return value

    @field_validator("tz")
    @classmethod
    def _check_tz(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"invalid TZ: {value}") from exc
        return value

    @model_validator(mode="after")
    def _check_values(self) -> Settings:
        if self.puid < 0 or self.pgid < 0:
            raise ValueError("PUID and PGID must be >= 0")
        if self.backup_keep < 0:
            raise ValueError("BACKUP_KEEP must be >= 0")
        if not str(self.archive_root).strip() or not str(self.config_dir).strip():
            raise ValueError("ARCHIVE_ROOT and CONFIG_DIR must not be empty")
        archive = self.archive_root.resolve()
        config = self.config_dir.resolve()
        cloud = self.cloud_root.resolve() if self.cloud_root is not None else None
        if cloud is not None:
            if archive == cloud:
                raise ValueError("ARCHIVE_CLOUD_ROOT must differ from ARCHIVE_ROOT")
            if archive.is_relative_to(cloud) or cloud.is_relative_to(archive):
                raise ValueError("ARCHIVE_CLOUD_ROOT must not be nested inside ARCHIVE_ROOT")
        backup = self.backup_dir.resolve()
        roots = [("ARCHIVE_ROOT", archive), ("CONFIG_DIR", config)]
        if cloud is not None:
            roots.append(("ARCHIVE_CLOUD_ROOT", cloud))
        for label, root in roots:
            if (
                backup == root
                or backup.is_relative_to(root)
                or root.is_relative_to(backup)
            ):
                raise ValueError(f"BACKUP_DIR must not overlap {label}")
        return self

    @property
    def db_path(self) -> Path:
        return self.config_dir / "archive.db"

    @property
    def logs_dir(self) -> Path:
        return self.config_dir / "logs"

    @property
    def inbound_dir(self) -> Path:
        return self.archive_root / "_inbound"

    @property
    def tzinfo(self) -> ZoneInfo:
        return ZoneInfo(self.tz)

    def archive_writable(self) -> bool:
        return root_writable(self.archive_root)


def root_writable(root: Path, *, create: bool = True) -> bool:
    """Return True when a probe file can be written under root."""
    probe = root / ".retro-archive-write-test"
    try:
        if create:
            root.mkdir(parents=True, exist_ok=True)
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]


def ensure_dirs(settings: Settings) -> None:
    for d in (settings.config_dir, settings.logs_dir, settings.archive_root, settings.inbound_dir):
        os.makedirs(d, exist_ok=True)


def ensure_inbound_dir(settings: Settings) -> bool:
    """Create _inbound on demand; return False and log on failure."""
    try:
        settings.inbound_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        log.warning("cannot create inbound directory %s: %s", settings.inbound_dir, exc)
        return False
    return True
