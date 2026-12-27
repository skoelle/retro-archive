# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Nightly SQLite backups of the archive index with rotation and catch-up scheduling."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import sqlite3
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

from .config import Settings

log = logging.getLogger(__name__)

BACKUP_PATTERN = re.compile(r"^archive-(\d{8})-(\d{6})\.db$")
BACKUP_TIME = time(0, 30)


@dataclass
class BackupStatus:
    """In-memory backup status shown on the Admin page."""

    last_success_path: Path | None = None
    last_success_at: datetime | None = None
    last_error: str | None = None
    last_error_at: datetime | None = None
    next_run: datetime | None = None

    @classmethod
    def from_directory(cls, settings: Settings) -> BackupStatus:
        status = cls()
        latest = latest_backup(settings)
        if latest is not None:
            status.last_success_path, status.last_success_at = latest
        return status


def _local_now(settings: Settings, now: datetime | None = None) -> datetime:
    tz = settings.tzinfo
    if now is None:
        return datetime.now(tz)
    if now.tzinfo is None:
        return now.replace(tzinfo=tz)
    return now.astimezone(tz)


def _backup_date(name: str) -> date | None:
    match = BACKUP_PATTERN.match(name)
    if match is None:
        return None
    try:
        return datetime.strptime(match.group(1), "%Y%m%d").date()
    except ValueError:
        return None


def _backup_datetime(settings: Settings, name: str) -> datetime | None:
    match = BACKUP_PATTERN.match(name)
    if match is None:
        return None
    try:
        parsed = datetime.strptime(f"{match.group(1)}-{match.group(2)}", "%Y%m%d-%H%M%S")
    except ValueError:
        return None
    return parsed.replace(tzinfo=settings.tzinfo)


def _is_backup_file(path: Path) -> bool:
    try:
        return path.is_file() and not path.is_symlink()
    except OSError:
        return False


def latest_backup(settings: Settings) -> tuple[Path, datetime] | None:
    """Return the newest regular backup file and its local timestamp."""
    try:
        candidates = [
            (path, _backup_datetime(settings, path.name))
            for path in settings.backup_dir.iterdir()
            if _is_backup_file(path) and BACKUP_PATTERN.match(path.name)
        ]
    except OSError:
        return None
    valid = [(path, timestamp) for path, timestamp in candidates if timestamp is not None]
    if not valid:
        return None
    return max(valid, key=lambda item: (item[1], item[0].name))


def has_backup_for_date(settings: Settings, day: date) -> bool:
    """Return True when BACKUP_DIR contains a matching backup for the local day."""
    try:
        for path in settings.backup_dir.iterdir():
            if not _is_backup_file(path):
                continue
            if _backup_date(path.name) == day:
                return True
    except OSError:
        return False
    return False


def backup_due(settings: Settings, now: datetime | None = None) -> bool:
    """Return True after 00:30 local time when today's backup is missing."""
    local_now = _local_now(settings, now)
    scheduled = local_now.replace(hour=BACKUP_TIME.hour, minute=BACKUP_TIME.minute, second=0, microsecond=0)
    if local_now < scheduled:
        return False
    return not has_backup_for_date(settings, local_now.date())


def next_backup_at(settings: Settings, now: datetime | None = None) -> datetime:
    """Return the next local 00:30 slot after (or later today from) now."""
    local_now = _local_now(settings, now)
    scheduled = local_now.replace(hour=BACKUP_TIME.hour, minute=BACKUP_TIME.minute, second=0, microsecond=0)
    if local_now < scheduled:
        return scheduled
    next_day = local_now.date() + timedelta(days=1)
    return datetime.combine(next_day, BACKUP_TIME, tzinfo=settings.tzinfo)


def _verify_backup(path: Path) -> bool:
    try:
        conn = sqlite3.connect(path, timeout=10)
        try:
            row = conn.execute("PRAGMA integrity_check").fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return False
    return bool(row and row[0] == "ok")


def _remove_temp(tmp: Path) -> None:
    for path in (tmp, Path(f"{tmp}-wal"), Path(f"{tmp}-shm")):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            log.warning("could not remove temporary backup file %s: %s", path, exc)


def prune_backups(settings: Settings) -> int:
    """Keep the newest backup per local day and the newest BACKUP_KEEP days."""
    try:
        files = [
            path
            for path in settings.backup_dir.iterdir()
            if _is_backup_file(path) and BACKUP_PATTERN.match(path.name)
        ]
    except OSError as exc:
        log.warning("could not list backup directory %s: %s", settings.backup_dir, exc)
        return 0
    by_day: dict[date, list[Path]] = {}
    for path in files:
        day = _backup_date(path.name)
        if day is None:
            continue
        by_day.setdefault(day, []).append(path)
    newest_per_day: dict[date, Path] = {}
    to_delete: list[Path] = []
    for day, day_files in by_day.items():
        day_files.sort(key=lambda path: path.name)
        newest_per_day[day] = day_files[-1]
        to_delete.extend(day_files[:-1])
    if settings.backup_keep > 0:
        days = sorted(newest_per_day, reverse=True)
        to_delete.extend(newest_per_day[day] for day in days[settings.backup_keep :])
    removed = 0
    for old in sorted(set(to_delete), key=lambda path: path.name):
        try:
            old.unlink()
            removed += 1
        except OSError as exc:
            log.warning("could not remove old backup %s: %s", old, exc)
    return removed


def _record_error(status: BackupStatus | None, message: str, now: datetime) -> None:
    if status is None:
        return
    status.last_error = " ".join(str(message).split())[:300]
    status.last_error_at = now


def backup_database(
    settings: Settings,
    *,
    now: datetime | None = None,
    status: BackupStatus | None = None,
) -> Path | None:
    """Write one consistent snapshot of CONFIG_DIR/archive.db into BACKUP_DIR.

    Never raises: all failures are logged and the service keeps running.
    """
    local_now = _local_now(settings, now)
    source_path = settings.db_path
    if not source_path.is_file():
        message = f"Source database not found: {source_path}"
        _record_error(status, message, local_now)
        log.warning("backup skipped: %s", message)
        return None
    target = settings.backup_dir / f"archive-{local_now.strftime('%Y%m%d-%H%M%S')}.db"
    tmp: Path | None = None
    try:
        settings.backup_dir.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.is_symlink():
            message = f"Target already exists: {target}"
            _record_error(status, message, local_now)
            log.warning("backup skipped: %s", message)
            return None
        fd, temp_name = tempfile.mkstemp(dir=settings.backup_dir, prefix=".archive-", suffix=".tmp")
        os.close(fd)
        tmp = Path(temp_name)
        source = sqlite3.connect(source_path, timeout=10)
        try:
            destination = sqlite3.connect(tmp, timeout=10)
            try:
                destination.execute("PRAGMA journal_mode=DELETE")
                source.backup(destination)
                destination.commit()
            finally:
                destination.close()
        finally:
            source.close()
        converted = sqlite3.connect(tmp, timeout=10)
        try:
            converted.execute("PRAGMA journal_mode=DELETE")
        finally:
            converted.close()
        if not _verify_backup(tmp):
            _record_error(status, "Backup integrity check failed", local_now)
            log.error("backup integrity check failed: %s", target)
            return None
        for suffix in ("-wal", "-shm"):
            sidecar = Path(f"{tmp}{suffix}")
            sidecar.unlink(missing_ok=True)
        if target.exists() or target.is_symlink():
            message = f"Target already exists before rename: {target}"
            _record_error(status, message, local_now)
            log.warning("backup skipped: %s", message)
            return None
        os.replace(tmp, target)
        tmp = None
    except Exception as exc:  # noqa: BLE001
        _record_error(status, f"Backup failed: {exc}", local_now)
        log.warning("backup failed: %s", exc)
        return None
    finally:
        if tmp is not None:
            _remove_temp(tmp)
    if status is not None:
        status.last_success_path = target
        status.last_success_at = local_now
    try:
        prune_backups(settings)
    except Exception as exc:  # noqa: BLE001
        log.warning("backup rotation failed: %s", exc)
    log.info("backup written: %s", target)
    return target


async def run_backup_now(
    settings: Settings,
    status: BackupStatus,
    lock: asyncio.Lock,
    *,
    now: datetime | None = None,
) -> tuple[Path | None, bool]:
    """Run a backup unless another run holds the shared lock."""
    if lock.locked():
        return None, False
    async with lock:
        path = await asyncio.to_thread(backup_database, settings, now=now, status=status)
    return path, True


class BackupScheduler:
    """Small asyncio loop for the nightly backup and startup catch-up."""

    def __init__(
        self,
        settings: Settings,
        now_fn: Callable[[], datetime] | None = None,
        *,
        status: BackupStatus | None = None,
        lock: asyncio.Lock | None = None,
    ) -> None:
        self.settings = settings
        self._now_fn = now_fn or (lambda: _local_now(settings))
        self.status = status or BackupStatus.from_directory(settings)
        if self.status.next_run is None:
            self.status.next_run = next_backup_at(settings)
        self.lock = lock or asyncio.Lock()
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._attempted_date: date | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="retro-archive-backup")

    async def stop(self) -> None:
        self._stop.set()
        task = self._task
        self._task = None
        if task is not None:
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def _run(self) -> None:
        while not self._stop.is_set():
            now = _local_now(self.settings, self._now_fn())
            if backup_due(self.settings, now) and self._attempted_date != now.date():
                self._attempted_date = now.date()
                try:
                    async with self.lock:
                        await asyncio.to_thread(
                            backup_database,
                            self.settings,
                            now=now,
                            status=self.status,
                        )
                except Exception as exc:  # noqa: BLE001
                    _record_error(self.status, f"Backup task failed: {exc}", now)
                    log.warning("backup task failed: %s", exc)
            wait_until = next_backup_at(self.settings, now)
            self.status.next_run = wait_until
            timeout = max(wait_until.timestamp() - now.timestamp(), 0.0)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=timeout)
            except TimeoutError:
                continue
