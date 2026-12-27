# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from app import backup
from app.backup import (
    BackupScheduler,
    BackupStatus,
    backup_database,
    backup_due,
    latest_backup,
    next_backup_at,
    run_backup_now,
)
from app.config import Settings

TZ = ZoneInfo("Europe/Berlin")
FIXED = datetime(2026, 12, 27, 0, 31, 15, tzinfo=TZ)


def make_settings(tmp_path: Path, **kw) -> Settings:
    config = tmp_path / "config"
    config.mkdir(exist_ok=True)
    backup_dir = kw.pop("backup_dir", tmp_path / "backup")
    return Settings(
        archive_root=tmp_path / "archive",
        config_dir=config,
        backup_dir=backup_dir,
        tz="Europe/Berlin",
        **kw,
    )


def make_db(settings: Settings, rows: int = 3) -> None:
    settings.config_dir.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(settings.db_path)
    try:
        con.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
        for index in range(rows):
            con.execute("INSERT INTO items (name) VALUES (?)", (f"item-{index}",))
        con.commit()
    finally:
        con.close()


def count(db_file: Path) -> int:
    con = sqlite3.connect(db_file)
    try:
        return con.execute("SELECT count(*) FROM items").fetchone()[0]
    finally:
        con.close()


def backup_names(settings: Settings) -> list[str]:
    return sorted(
        path.name
        for path in settings.backup_dir.iterdir()
        if backup.BACKUP_PATTERN.match(path.name)
    )


def test_backup_creates_consistent_copy_with_local_filename(tmp_path):
    settings = make_settings(tmp_path)
    make_db(settings, rows=3)
    log_dir = settings.config_dir / "logs"
    log_dir.mkdir()
    (log_dir / "app.log").write_text("log", encoding="utf-8")

    out = backup_database(settings, now=FIXED)

    assert out == settings.backup_dir / "archive-20261227-003115.db"
    assert out.is_file()
    assert count(out) == 3
    con = sqlite3.connect(out)
    try:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        con.close()
    assert not out.with_name(out.name + "-wal").exists()
    assert not out.with_name(out.name + "-shm").exists()
    assert [path.name for path in settings.backup_dir.iterdir()] == [out.name]


def test_backup_includes_open_wal_writes(tmp_path):
    settings = make_settings(tmp_path)
    make_db(settings, rows=2)
    con = sqlite3.connect(settings.db_path)
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA wal_autocheckpoint=0")
        con.execute("INSERT INTO items (name) VALUES ('open-writer')")
        con.commit()
        assert Path(f"{settings.db_path}-wal").exists()
        out = backup_database(settings, now=FIXED)
        assert out is not None
        assert count(out) == 3
    finally:
        con.close()
    assert not out.with_name(out.name + "-wal").exists()
    assert not out.with_name(out.name + "-shm").exists()


def test_backup_wal_source_uses_delete_journal_and_leaves_no_sidecars(tmp_path):
    settings = make_settings(tmp_path)
    make_db(settings, rows=2)
    writer = sqlite3.connect(settings.db_path)
    try:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() == "wal"
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO items (name) VALUES ('uncheckpointed')")
        writer.commit()
        source_wal = Path(f"{settings.db_path}-wal")
        assert source_wal.exists() and source_wal.stat().st_size > 0

        out = backup_database(settings, now=FIXED)

        assert out is not None
        assert not Path(f"{out}-wal").exists()
        assert not Path(f"{out}-shm").exists()
        assert backup._verify_backup(out) is True
        assert not Path(f"{out}-wal").exists()
        assert not Path(f"{out}-shm").exists()
        con = sqlite3.connect(out)
        try:
            assert con.execute("PRAGMA journal_mode").fetchone()[0].lower() == "delete"
            assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert con.execute("SELECT count(*) FROM items").fetchone()[0] == 3
        finally:
            con.close()
        assert not Path(f"{out}-wal").exists()
        assert not Path(f"{out}-shm").exists()
    finally:
        writer.close()


def test_backup_integrity_failure_removes_temp_and_does_not_rotate(tmp_path, monkeypatch):
    settings = make_settings(tmp_path, backup_keep=1)
    make_db(settings)
    settings.backup_dir.mkdir()
    old = settings.backup_dir / "archive-20260101-003000.db"
    old.write_bytes(b"old")
    monkeypatch.setattr(backup, "_verify_backup", lambda path: False)

    assert backup_database(settings, now=FIXED) is None

    assert old.is_file()
    assert [path.name for path in settings.backup_dir.iterdir()] == [old.name]


def test_backup_verify_exception_is_contained(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    make_db(settings)

    def explode(path: Path) -> bool:
        raise RuntimeError("verify failed")

    monkeypatch.setattr(backup, "_verify_backup", explode)

    assert backup_database(settings, now=FIXED) is None
    assert settings.backup_dir.is_dir()
    assert list(settings.backup_dir.iterdir()) == []


def test_backup_does_not_overwrite_existing_target(tmp_path):
    settings = make_settings(tmp_path)
    make_db(settings)
    settings.backup_dir.mkdir()
    target = settings.backup_dir / "archive-20261227-003115.db"
    target.write_bytes(b"existing")

    assert backup_database(settings, now=FIXED) is None

    assert target.read_bytes() == b"existing"
    assert [path.name for path in settings.backup_dir.iterdir()] == [target.name]


def test_backup_rotates_only_matching_backup_files(tmp_path):
    settings = make_settings(tmp_path, backup_keep=2)
    make_db(settings)
    settings.backup_dir.mkdir()
    for day in range(1, 6):
        (settings.backup_dir / f"archive-2025010{day}-003000.db").write_bytes(b"old")
    unrelated = [
        "unrelated.db",
        "archive-foo.db",
        "archive-2025010x-003000.db",
        ".archive-20250106-003000.db.tmp",
    ]
    for name in unrelated:
        (settings.backup_dir / name).write_bytes(b"keep")

    out = backup_database(settings, now=FIXED)

    assert out is not None
    assert backup_names(settings) == ["archive-20250105-003000.db", out.name]
    for name in unrelated:
        assert (settings.backup_dir / name).read_bytes() == b"keep"


def test_backup_keep_zero_keeps_unlimited_days_but_one_per_day(tmp_path):
    settings = make_settings(tmp_path, backup_keep=0)
    make_db(settings)
    settings.backup_dir.mkdir()
    for day in range(1, 6):
        for stamp in ("003000", "010000", "020000"):
            (settings.backup_dir / f"archive-2025010{day}-{stamp}.db").write_bytes(b"old")

    out = backup_database(settings, now=FIXED)

    assert out is not None
    assert backup_names(settings) == [
        *(f"archive-2025010{day}-020000.db" for day in range(1, 6)),
        out.name,
    ]


def test_backup_keeps_newest_file_per_day_and_backup_keep_days(tmp_path):
    settings = make_settings(tmp_path, backup_keep=2)
    make_db(settings)
    settings.backup_dir.mkdir()
    for day in range(1, 6):
        for stamp in ("003000", "010000"):
            (settings.backup_dir / f"archive-2025010{day}-{stamp}.db").write_bytes(b"old")

    out = backup_database(settings, now=FIXED)

    assert out is not None
    assert backup_names(settings) == ["archive-20250105-010000.db", out.name]


def test_manual_same_day_backup_does_not_displace_older_day(tmp_path):
    settings = make_settings(tmp_path, backup_keep=2)
    make_db(settings)
    settings.backup_dir.mkdir()
    older_day = settings.backup_dir / "archive-20261220-003000.db"
    older_day.write_bytes(b"day-20")
    same_day_old = settings.backup_dir / "archive-20261226-003000.db"
    same_day_old.write_bytes(b"day-26-old")
    manual_now = datetime(2026, 12, 26, 12, 0, tzinfo=TZ)

    out = backup_database(settings, now=manual_now)

    assert out is not None
    assert out.name == "archive-20261226-120000.db"
    assert backup_names(settings) == [older_day.name, out.name]
    assert not same_day_old.exists()


def test_backup_rotation_skips_symlinks_and_directories(tmp_path):
    settings = make_settings(tmp_path, backup_keep=1)
    make_db(settings)
    settings.backup_dir.mkdir()
    real_target = tmp_path / "real.db"
    real_target.write_bytes(b"real")
    symlink = settings.backup_dir / "archive-20250101-003000.db"
    symlink.symlink_to(real_target)
    directory = settings.backup_dir / "archive-20250102-003000.db"
    directory.mkdir()
    old_regular = settings.backup_dir / "archive-20250103-003000.db"
    old_regular.write_bytes(b"old")

    out = backup_database(settings, now=FIXED)

    assert out is not None
    assert not old_regular.exists()
    assert symlink.is_symlink()
    assert directory.is_dir()
    assert real_target.is_file()


def test_backup_missing_source(tmp_path):
    settings = make_settings(tmp_path)

    assert backup_database(settings, now=FIXED) is None
    assert not settings.backup_dir.exists()


def test_backup_unwritable_target(tmp_path):
    blocker = tmp_path / "backup"
    blocker.write_bytes(b"not a directory")
    settings = make_settings(tmp_path, backup_dir=blocker)
    make_db(settings)

    assert backup_database(settings, now=FIXED) is None
    assert blocker.read_bytes() == b"not a directory"


def test_backup_due_uses_local_time_and_filename_date(tmp_path):
    settings = make_settings(tmp_path)

    def local(day: int, hour: int, minute: int) -> datetime:
        return datetime(2026, 12, day, hour, minute, tzinfo=TZ)

    assert backup_due(settings, local(27, 0, 29)) is False
    assert backup_due(settings, local(27, 0, 30)) is True
    assert backup_due(settings, datetime(2026, 12, 26, 23, 30, tzinfo=timezone.utc)) is True

    settings.backup_dir.mkdir()
    (settings.backup_dir / "archive-20261227-001500.db").write_bytes(b"today")
    assert backup_due(settings, local(27, 1, 0)) is False
    assert backup_due(settings, local(28, 1, 0)) is True


def test_backup_due_ignores_temp_and_unrelated_files(tmp_path):
    settings = make_settings(tmp_path)
    settings.backup_dir.mkdir()
    (settings.backup_dir / ".archive-20261227-003000.db.tmp").write_bytes(b"temp")
    (settings.backup_dir / "archive-20261227-00300.db").write_bytes(b"wrong")
    (settings.backup_dir / "archive-20261227-003000.db-wal").write_bytes(b"wal")

    assert backup_due(settings, datetime(2026, 12, 27, 1, 0, tzinfo=TZ)) is True


def test_next_backup_at_uses_next_local_slot(tmp_path):
    settings = make_settings(tmp_path)

    def local(day: int, hour: int, minute: int) -> datetime:
        return datetime(2026, 12, day, hour, minute, tzinfo=TZ)

    assert next_backup_at(settings, local(27, 0, 29)) == local(27, 0, 30)
    assert next_backup_at(settings, local(27, 0, 30)) == local(28, 0, 30)
    assert next_backup_at(settings, local(27, 1, 0)) == local(28, 0, 30)


def test_scheduler_task_writes_backup(tmp_path):
    settings = make_settings(tmp_path)
    make_db(settings, rows=1)
    fixed = datetime(2026, 12, 27, 1, 0, tzinfo=TZ)

    async def scenario() -> list[Path]:
        scheduler = BackupScheduler(settings, now_fn=lambda: fixed)
        scheduler.start()
        try:
            for _ in range(200):
                if settings.backup_dir.exists():
                    files = sorted(settings.backup_dir.glob("archive-????????-??????.db"))
                    if files:
                        return files
                await asyncio.sleep(0.01)
            return []
        finally:
            await scheduler.stop()

    files = asyncio.run(scenario())
    assert [path.name for path in files] == ["archive-20261227-010000.db"]


def test_scheduler_skips_existing_daily_backup(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    settings.backup_dir.mkdir()
    (settings.backup_dir / "archive-20261227-000100.db").write_bytes(b"existing")
    calls: list[object] = []
    monkeypatch.setattr(backup, "backup_database", lambda *args, **kwargs: calls.append(1))
    fixed = datetime(2026, 12, 27, 1, 0, tzinfo=TZ)

    async def scenario() -> None:
        scheduler = BackupScheduler(settings, now_fn=lambda: fixed)
        scheduler.start()
        try:
            await asyncio.sleep(0.05)
        finally:
            await scheduler.stop()

    asyncio.run(scenario())
    assert calls == []


def test_scheduler_failed_catch_up_waits_and_restart_retries(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    fixed = datetime(2026, 12, 27, 1, 0, tzinfo=TZ)
    calls: list[datetime | None] = []

    def fail(
        settings: Settings,
        *,
        now: datetime | None = None,
        status: BackupStatus | None = None,
    ) -> None:
        calls.append(now)
        return None

    monkeypatch.setattr(backup, "backup_database", fail)

    async def run_scheduler(expected_calls: int) -> None:
        scheduler = BackupScheduler(settings, now_fn=lambda: fixed)
        scheduler.start()
        try:
            for _ in range(200):
                if len(calls) >= expected_calls:
                    break
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.05)
        finally:
            await scheduler.stop()

    asyncio.run(run_scheduler(1))
    assert len(calls) == 1
    assert backup_due(settings, fixed) is True

    asyncio.run(run_scheduler(2))
    assert len(calls) == 2


def test_latest_backup_derived_from_directory(tmp_path):
    settings = make_settings(tmp_path)
    settings.backup_dir.mkdir()
    older = settings.backup_dir / "archive-20261226-230000.db"
    older.write_bytes(b"older")
    newer = settings.backup_dir / "archive-20261227-003115.db"
    newer.write_bytes(b"newer")
    (settings.backup_dir / ".archive-20261227-010000.db.tmp").write_bytes(b"temp")

    latest = latest_backup(settings)
    status = BackupStatus.from_directory(settings)

    assert latest == (newer, FIXED)
    assert status.last_success_path == newer
    assert status.last_success_at == FIXED


def test_backup_status_records_success_and_error(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    make_db(settings)
    status = BackupStatus()

    out = backup_database(settings, now=FIXED, status=status)

    assert out is not None
    assert status.last_success_path == out
    assert status.last_success_at == FIXED
    assert status.last_error is None

    monkeypatch.setattr(backup, "_verify_backup", lambda path: False)
    failed = backup_database(settings, now=datetime(2026, 12, 28, 0, 30, tzinfo=TZ), status=status)
    assert failed is None
    assert status.last_error == "Backup integrity check failed"
    assert status.last_error_at == datetime(2026, 12, 28, 0, 30, tzinfo=TZ)
    assert status.last_success_path == out


def test_backup_now_rejects_concurrent_run(tmp_path):
    settings = make_settings(tmp_path)
    make_db(settings)
    status = BackupStatus()

    async def scenario() -> tuple[tuple[Path | None, bool], tuple[Path | None, bool]]:
        lock = asyncio.Lock()
        await lock.acquire()
        rejected = await run_backup_now(settings, status, lock, now=FIXED)
        lock.release()
        accepted = await run_backup_now(settings, status, lock, now=FIXED)
        return rejected, accepted

    rejected, accepted = asyncio.run(scenario())

    assert rejected == (None, False)
    assert accepted[0] is not None
    assert accepted[1] is True
    assert len(backup_names(settings)) == 1
