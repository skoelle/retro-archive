# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from app import db, guides, jobqueue, sidecar
from app.config import Settings
from app.inbound import InboundConflict, InboundValidationError
from app.jobqueue import JobNotFound, JobNotRetryable, JobQueue
from tests.fixtures.fake_aria2 import FakeAria2

URL = "https://example.org/file.zip"


def _settings(tmp_path: Path) -> Settings:
    return Settings(archive_root=tmp_path / "archive", config_dir=tmp_path / "config")


def _status(
    gid: str,
    status: str,
    *,
    total: str = "100",
    completed: str = "0",
    directory: str = "/archive/_inbound",
    files: list[dict[str, str]] | None = None,
    **extra: str,
) -> dict:
    paths = files if files is not None else [{"path": f"{directory}/file.zip"}]
    return {
        "gid": gid,
        "status": status,
        "totalLength": total,
        "completedLength": completed,
        "dir": directory,
        "files": paths,
        **extra,
    }


def _write_inbound(cfg: Settings, name: str, data: bytes = b"PK\x03\x04file"):
    cfg.inbound_dir.mkdir(parents=True, exist_ok=True)
    path = cfg.inbound_dir / name
    path.write_bytes(data)
    return path


def test_enqueue_recreates_missing_inbound_directory(tmp_path, clean_env, fake_aria2: FakeAria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    client = fake_aria2.client()
    queue = JobQueue(cfg, client)
    try:
        assert not cfg.inbound_dir.exists()
        queue.enqueue(URL)
        assert cfg.inbound_dir.is_dir()
    finally:
        asyncio.run(client.aclose())


def test_enqueue_stores_category_intent(tmp_path, clean_env, fake_aria2: FakeAria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    client = fake_aria2.client()
    queue = JobQueue(cfg, client)
    try:
        job, created = queue.enqueue(
            URL,
            title="Category Title",
            platform="  Amiga  ",
            kind="collection",
            group="01_Collections",
        )
        assert created
        assert job["platform"] == "Amiga" and job["kind"] == "collection"
        assert job["group"] == "01_Collections"
        assert job["category_status"] == "pending"
        assert job["category_path"] is None and job["category_error"] is None

        plain, created_plain = queue.enqueue("https://example.org/plain.zip")
        assert created_plain
        assert plain["platform"] is None and plain["kind"] is None and plain["group"] is None
        assert plain["category_status"] is None
    finally:
        asyncio.run(client.aclose())


@pytest.mark.parametrize(
    "category",
    [
        {"platform": "Amiga"},
        {"kind": "collection"},
        {"group": "01_Collections"},
        {"platform": "Amiga", "kind": "collection"},
        {"platform": "../escape", "kind": "collection", "group": "01_Collections"},
        {"platform": "Amiga", "kind": "bogus", "group": "01_Collections"},
        {"platform": "Amiga", "kind": "collection", "group": "99_Other"},
        {"platform": "Amiga", "kind": "device_installation", "group": "01_Collections"},
        {
            "platform": "Amiga",
            "kind": "emulator",
            "group": "12_Device_Installations",
            "target_device": "macOS",
        },
        {
            "platform": "Amiga",
            "kind": "device_installation",
            "group": "12_Device_Installations",
        },
    ],
)
def test_enqueue_rejects_invalid_category(
    tmp_path, clean_env, fake_aria2: FakeAria2, category
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    client = fake_aria2.client()
    queue = JobQueue(cfg, client)
    try:
        with pytest.raises(InboundValidationError):
            queue.enqueue(URL, **category)
        assert queue.list_jobs() == []
    finally:
        asyncio.run(client.aclose())


def test_auto_categorizes_after_download(tmp_path, clean_env, fake_aria2: FakeAria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    source = _write_inbound(cfg, "file.zip")
    original = source.read_bytes()
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(source)}],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queued, created = queue.enqueue(
                URL,
                title="Auto File",
                note="auto note",
                platform="Amiga",
                kind="collection",
                group="01_Collections",
            )
            assert created
            assert await queue.process_one() is True
            return queued, queue.list_jobs()[0]
        finally:
            await client.aclose()

    queued, done = asyncio.run(scenario())
    target = cfg.archive_root / "01_Collections" / "Amiga" / "file"
    assert done["id"] == queued["id"] and done["status"] == "done"
    assert done["category_status"] == "done"
    assert done["category_path"] == "01_Collections/Amiga/file"
    assert done["category_error"] is None and done["error"] is None
    assert not source.exists()
    assert (target / "file.zip").read_bytes() == original
    with db.session_scope() as conn:
        row = conn.execute(
            "SELECT * FROM entries WHERE path = '01_Collections/Amiga/file'"
        ).fetchone()
    assert row is not None
    assert row["title"] == "Auto File" and row["platform"] == "Amiga"
    assert row["source_url"] == URL and row["notes"] == "auto note"


def test_auto_categorizes_device_image_without_derived_target_device(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    source = _write_inbound(cfg, "boot.img")
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(source)}],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queued, created = queue.enqueue(
                URL,
                title="Boot Image",
                platform="MiSTer",
                kind="device_image",
                group="11_Device_Images",
            )
            assert created
            assert await queue.process_one() is True
            return queued, queue.list_jobs()[0]
        finally:
            await client.aclose()

    _queued, done = asyncio.run(scenario())
    assert done["category_status"] == "done"
    assert done["category_path"] == "11_Device_Images/MiSTer/boot"
    target = cfg.archive_root / "11_Device_Images" / "MiSTer" / "boot"
    assert (target / "boot.img").is_file()
    with db.session_scope() as conn:
        row = conn.execute(
            "SELECT target_device FROM entries WHERE path = '11_Device_Images/MiSTer/boot'"
        ).fetchone()
    assert row["target_device"] is None


def test_auto_categorizes_hidden_prefixed_download(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    source = _write_inbound(cfg, "_name.zip")
    original = source.read_bytes()
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(source)}],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queued, created = queue.enqueue(
                URL,
                title="Hidden Name",
                platform="Amiga",
                kind="collection",
                group="01_Collections",
            )
            assert created
            assert await queue.process_one() is True
            return queued, queue.list_jobs()[0]
        finally:
            await client.aclose()

    queued, done = asyncio.run(scenario())
    target = cfg.archive_root / "01_Collections" / "Amiga" / "name"
    assert done["id"] == queued["id"] and done["status"] == "done"
    assert done["category_status"] == "done"
    assert done["category_path"] == "01_Collections/Amiga/name"
    assert done["category_error"] is None and done["error"] is None
    assert not source.exists()
    assert (target / "_name.zip").read_bytes() == original


def test_auto_categorization_conflict_leaves_inbound_item(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    source = _write_inbound(cfg, "file.zip")
    target = cfg.archive_root / "01_Collections" / "Amiga" / "file"
    target.mkdir(parents=True)
    sentinel = target / "keep.txt"
    sentinel.write_text("existing", encoding="utf-8")
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(source)}],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queue.enqueue(
                URL,
                platform="Amiga",
                kind="collection",
                group="01_Collections",
            )
            await queue.process_one()
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["status"] == "done" and job["error"] is None
    assert job["category_status"] == "failed"
    assert job["category_path"] is None
    assert "target already exists" in job["category_error"]
    assert source.is_file()
    assert sentinel.read_text(encoding="utf-8") == "existing"
    assert not (target / "meta.yaml").exists()


def test_auto_categorization_rejects_multiple_results(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    first = _write_inbound(cfg, "first.zip", b"first")
    second = _write_inbound(cfg, "second.zip", b"second")
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(first)}, {"path": str(second)}],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queue.enqueue(
                URL,
                platform="Amiga",
                kind="collection",
                group="01_Collections",
            )
            await queue.process_one()
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["status"] == "done"
    assert job["category_status"] == "failed"
    assert "multiple downloaded items" in job["category_error"]
    assert job["category_path"] is None
    assert first.is_file() and second.is_file()


def test_startup_cleanup_removes_untracked_aria2_downloads(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    fake_aria2.statuses.update(
        {
            "gid-keep": {
                "gid": "gid-keep",
                "status": "active",
                "totalLength": "10",
                "completedLength": "1",
                "dir": str(cfg.inbound_dir),
                "files": [{"path": str(cfg.inbound_dir / "keep.zip")}],
            },
            "gid-orphan": {
                "gid": "gid-orphan",
                "status": "active",
                "totalLength": "10",
                "completedLength": "1",
                "dir": str(cfg.inbound_dir),
                "files": [{"path": str(cfg.inbound_dir / "orphan.zip")}],
            },
            "gid-waiting": {
                "gid": "gid-waiting",
                "status": "waiting",
                "totalLength": "0",
                "completedLength": "0",
            },
        }
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            job, _ = queue.enqueue(URL, title="Keep")
            with db.session_scope() as conn:
                conn.execute(
                    "UPDATE jobs SET status = 'running', gid = 'gid-keep' WHERE id = ?",
                    (job["id"],),
                )
            result = await queue._cleanup_untracked_downloads()
            return result, set(fake_aria2.statuses)
        finally:
            await client.aclose()

    result, remaining = asyncio.run(scenario())
    assert result is True
    assert "gid-keep" in remaining
    assert "gid-orphan" not in remaining and "gid-waiting" not in remaining
    removals = [
        call["params"]
        for call in fake_aria2.calls
        if call["method"] == "aria2.forceRemove"
    ]
    assert removals == [["gid-orphan"], ["gid-waiting"]]


def test_startup_cleanup_keeps_followed_child_gid(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    fake_aria2.statuses.update(
        {
            "gid-parent": {
                "gid": "gid-parent",
                "status": "complete",
                "totalLength": "10",
                "completedLength": "10",
                "dir": str(cfg.inbound_dir),
                "files": [],
                "followedBy": ["gid-child"],
            },
            "gid-child": {
                "gid": "gid-child",
                "status": "active",
                "totalLength": "100",
                "completedLength": "1",
                "dir": str(cfg.inbound_dir),
                "files": [{"path": str(cfg.inbound_dir / "child.zip")}],
            },
        }
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            job, _ = queue.enqueue(URL, title="Followed")
            with db.session_scope() as conn:
                conn.execute(
                    "UPDATE jobs SET status = 'running', gid = 'gid-parent' WHERE id = ?",
                    (job["id"],),
                )
            result = await queue._cleanup_untracked_downloads()
            return result, set(fake_aria2.statuses)
        finally:
            await client.aclose()

    result, remaining = asyncio.run(scenario())
    assert result is True
    assert {"gid-parent", "gid-child"} <= remaining


def test_failed_download_clears_pending_category(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    fake_aria2.method_errors["aria2.addUri"] = {"code": 1, "message": "download failed"}

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queue.enqueue(
                URL,
                platform="Amiga",
                kind="collection",
                group="01_Collections",
            )
            await queue.process_one()
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["status"] == "failed"
    assert job["category_status"] is None and job["category_error"] is None
    assert job["platform"] == "Amiga" and job["group"] == "01_Collections"


def test_pending_category_is_retried_by_background_worker(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    source = _write_inbound(cfg, "file.zip")

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        job, _ = queue.enqueue(
            URL,
            platform="Amiga",
            kind="collection",
            group="01_Collections",
        )
        with db.session_scope() as conn:
            conn.execute(
                "UPDATE jobs SET status = 'done', finished_at = '2026-12-24T00:00:00Z', "
                "files = '[\"file.zip\"]' WHERE id = ?",
                (job["id"],),
            )
        await queue.start()
        try:
            for _ in range(200):
                current = queue.list_jobs()[0]
                if current["category_status"] == "done":
                    return current
                await asyncio.sleep(0.01)
            return queue.list_jobs()[0]
        finally:
            await queue.stop()
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["category_status"] == "done"
    assert job["category_path"] == "01_Collections/Amiga/file"
    assert not source.exists()
    assert (cfg.archive_root / job["category_path"] / "file.zip").is_file()


def test_enqueue_duplicate_rules_and_listing(tmp_path, clean_env, fake_aria2: FakeAria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    client = fake_aria2.client()
    queue = JobQueue(cfg, client)
    try:
        job, created = queue.enqueue(URL, title="Title", note="Note")
        assert created is True
        assert job["status"] == "queued" and job["title"] == "Title" and job["note"] == "Note"
        assert job["gid"] is None and job["created_at"].endswith("Z")

        duplicate, created_dup = queue.enqueue(URL, title="Other")
        assert created_dup is False and duplicate["id"] == job["id"]

        with db.session_scope() as conn:
            conn.execute("UPDATE jobs SET status = 'done' WHERE id = ?", (job["id"],))
        duplicate_done, created_done = queue.enqueue(URL)
        assert created_done is False and duplicate_done["id"] == job["id"]

        with db.session_scope() as conn:
            conn.execute("UPDATE jobs SET status = 'failed' WHERE id = ?", (job["id"],))
        retry, created_retry = queue.enqueue(URL)
        assert created_retry is True and retry["id"] != job["id"]
        assert [item["id"] for item in queue.list_jobs()] == [retry["id"], job["id"]]
        assert [item["id"] for item in queue.list_jobs(limit=1)] == [retry["id"]]
    finally:
        asyncio.run(client.aclose())


def test_dismiss_only_removes_failed_and_cancelled_jobs(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    client = fake_aria2.client()
    queue = JobQueue(cfg, client)
    try:
        ids: dict[str, int] = {}
        for status in ("queued", "running", "done", "failed", "cancelled"):
            job, _ = queue.enqueue(f"https://example.org/{status}.zip")
            with db.session_scope() as conn:
                conn.execute(
                    "UPDATE jobs SET status = ? WHERE id = ?", (status, job["id"])
                )
            ids[status] = job["id"]

        assert queue.dismiss(ids["failed"]) is True
        assert queue.dismiss(ids["cancelled"]) is True
        for status in ("queued", "running", "done"):
            assert queue.dismiss(ids[status]) is False
        assert queue.dismiss(999999) is False
        assert {job["id"] for job in queue.list_jobs()} == {
            ids["queued"],
            ids["running"],
            ids["done"],
        }
    finally:
        asyncio.run(client.aclose())


def test_cancel_queued_job_keeps_files_and_allows_requeue(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    cfg.inbound_dir.mkdir(parents=True, exist_ok=True)
    partial = cfg.inbound_dir / "partial.zip"
    partial.write_bytes(b"partial")

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client)
        try:
            job, created = queue.enqueue(URL)
            assert created
            assert await queue.cancel(job["id"]) == "cancelled"
            assert await queue.cancel(job["id"]) == "conflict"
            final = queue.list_jobs()[0]
            requeued, created_again = queue.enqueue(URL)
            return job, final, requeued, created_again
        finally:
            await client.aclose()

    original, final, requeued, created_again = asyncio.run(scenario())
    assert final["id"] == original["id"]
    assert final["status"] == "cancelled"
    assert final["error"] == "cancelled by user"
    assert final["finished_at"]
    assert final["category_status"] is None
    assert partial.read_bytes() == b"partial"
    assert created_again and requeued["id"] != original["id"]


def test_cancel_running_job_stops_aria2_and_keeps_partial_files(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.01)
        task = None
        try:
            job, created = queue.enqueue(URL, title="Running")
            assert created
            task = asyncio.create_task(queue.process_one())
            for _ in range(200):
                current = queue.list_jobs()[0]
                if current["status"] == "running" and current["gid"]:
                    break
                await asyncio.sleep(0.01)
            partial = cfg.inbound_dir / "partial.zip"
            partial.write_bytes(b"partial")
            assert await queue.cancel(job["id"]) == "cancelled"
            assert await asyncio.wait_for(task, timeout=2) is True
            task = None
            return job, queue.list_jobs()[0], partial
        finally:
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            await client.aclose()

    original, final, partial = asyncio.run(scenario())
    assert final["id"] == original["id"]
    assert final["status"] == "cancelled"
    assert final["error"] == "cancelled by user"
    assert final["category_status"] is None
    assert partial.read_bytes() == b"partial"
    assert any(call["method"] == "aria2.forceRemove" for call in fake_aria2.calls)


def test_cancel_running_multi_url_job_stops_remaining_urls(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    second = "https://example.org/second.zip"

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.01)
        task = None
        try:
            job, created = queue.enqueue(URL, title="Pack", urls=[URL, second])
            assert created
            task = asyncio.create_task(queue.process_one())
            for _ in range(200):
                current = queue.list_jobs()[0]
                if current["status"] == "running" and current["gid"]:
                    break
                await asyncio.sleep(0.01)
            partial = cfg.inbound_dir / "Pack" / "part1.bin"
            partial.write_bytes(b"part")
            assert await queue.cancel(job["id"]) == "cancelled"
            assert await asyncio.wait_for(task, timeout=2) is True
            task = None
            return job, queue.list_jobs()[0], partial
        finally:
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            await client.aclose()

    original, final, partial = asyncio.run(scenario())
    assert final["id"] == original["id"]
    assert final["status"] == "cancelled"
    assert final["error"] == "cancelled by user"
    assert partial.read_bytes() == b"part"
    add_uri_calls = [
        call for call in fake_aria2.calls if call["method"] == "aria2.addUri"
    ]
    assert len(add_uri_calls) == 1


def test_cancel_reports_transport_failure_and_keeps_job_running(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    fake_aria2.statuses["gid-1"] = _status("gid-1", "active")

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client)
        try:
            job, _ = queue.enqueue(URL)
            with db.session_scope() as conn:
                conn.execute(
                    "UPDATE jobs SET status = 'running', gid = 'gid-1' WHERE id = ?",
                    (job["id"],),
                )
            fake_aria2.method_transport_errors["aria2.forceRemove"] = httpx.ConnectError(
                "aria2 down"
            )
            failed = await queue.cancel(job["id"])
            still_running = queue.list_jobs()[0]
            fake_aria2.method_transport_errors.pop("aria2.forceRemove", None)
            succeeded = await queue.cancel(job["id"])
            return failed, still_running, succeeded, queue.list_jobs()[0]
        finally:
            await client.aclose()

    failed, still_running, succeeded, final = asyncio.run(scenario())
    assert failed == "aria2_error"
    assert still_running["status"] == "running"
    assert succeeded == "cancelled"
    assert final["status"] == "cancelled"
    assert final["error"] == "cancelled by user"


def test_cancel_rejects_finished_and_missing_jobs(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client)
        try:
            done, _ = queue.enqueue(URL)
            failed, _ = queue.enqueue("https://example.org/failed.zip")
            with db.session_scope() as conn:
                conn.execute(
                    "UPDATE jobs SET status = 'done' WHERE id = ?", (done["id"],)
                )
                conn.execute(
                    "UPDATE jobs SET status = 'failed' WHERE id = ?", (failed["id"],)
                )
            return (
                await queue.cancel(done["id"]),
                await queue.cancel(failed["id"]),
                await queue.cancel(999999),
            )
        finally:
            await client.aclose()

    assert asyncio.run(scenario()) == ("conflict", "conflict", "not_found")


def test_retry_failed_and_cancelled_jobs_preserves_settings_in_place(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client)
        try:
            job, _ = queue.enqueue(
                URL,
                title="Retry Me",
                note="original note",
                platform="Amiga",
                kind="device_image",
                group="11_Device_Images",
                guide_url="https://guides.example/retry/",
                target_device="Pi400",
            )
            items = [
                {
                    "url": URL,
                    "gid": "gid-old",
                    "status": "failed",
                    "total_bytes": 1000,
                    "completed_bytes": 700,
                    "download_speed": 0,
                    "error": "boom",
                    "files": [],
                }
            ]
            with db.session_scope() as conn:
                conn.execute(
                    "UPDATE jobs SET status = 'failed', error = 'boom', gid = 'gid-old', "
                    "items = ?, total_bytes = 1000, completed_bytes = 700, "
                    "finished_at = '2026-01-01T00:00:00Z' WHERE id = ?",
                    (json.dumps(items), job["id"]),
                )
            retried = queue.retry(job["id"])
            cancelled, _ = queue.enqueue("https://example.org/cancelled.zip")
            with db.session_scope() as conn:
                conn.execute(
                    "UPDATE jobs SET status = 'cancelled' WHERE id = ?",
                    (cancelled["id"],),
                )
            retried_cancelled = queue.retry(cancelled["id"])
            return queue.list_jobs(), retried, retried_cancelled
        finally:
            await client.aclose()

    jobs, retried, retried_cancelled = asyncio.run(scenario())
    assert retried["id"] == next(job["id"] for job in jobs if job["title"] == "Retry Me")
    assert retried["status"] == "queued" and retried["error"] is None
    assert retried["finished_at"] is None
    assert retried["url"] == URL and retried["urls"] == [URL]
    assert retried["title"] == "Retry Me"
    assert retried["note"] == "original note"
    assert retried["guide_url"] == "https://guides.example/retry/"
    assert retried["platform"] == "Amiga" and retried["kind"] == "device_image"
    assert retried["group"] == "11_Device_Images"
    assert retried["target_device"] == "Pi400"
    assert retried["category_status"] == "pending"
    assert retried["gid"] == "gid-old"
    assert retried["total_bytes"] == 1000 and retried["completed_bytes"] == 700
    assert retried["items"][0]["gid"] == "gid-old"
    assert retried["items"][0]["status"] == "queued"
    assert retried["items"][0]["error"] is None
    assert retried["items"][0]["completed_bytes"] == 700
    assert retried_cancelled["status"] == "queued"
    assert retried_cancelled["id"] == next(
        job["id"] for job in jobs if job["url"] == "https://example.org/cancelled.zip"
    )
    assert retried_cancelled["title"] == ""
    assert retried_cancelled["url"] == "https://example.org/cancelled.zip"


def test_retry_rejects_non_retryable_active_and_missing_jobs(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client)
        try:
            outcomes = []
            for status in ("queued", "running", "done"):
                job, _ = queue.enqueue(f"https://example.org/{status}.zip")
                with db.session_scope() as conn:
                    conn.execute(
                        "UPDATE jobs SET status = ? WHERE id = ?", (status, job["id"])
                    )
                try:
                    queue.retry(job["id"])
                except JobNotRetryable as exc:
                    outcomes.append(str(exc))
            try:
                queue.retry(999999)
            except JobNotFound as exc:
                outcomes.append(str(exc))
            return outcomes
        finally:
            await client.aclose()

    assert asyncio.run(scenario()) == [
        "Only failed or cancelled jobs can be retried.",
        "Only failed or cancelled jobs can be retried.",
        "Only failed or cancelled jobs can be retried.",
        "Job not found.",
    ]


def test_retry_rejects_active_duplicate_and_allows_existing_multi_staging_folder(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    second = "https://example.org/second.zip"

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client)
        try:
            failed, _ = queue.enqueue(URL)
            with db.session_scope() as conn:
                conn.execute(
                    "UPDATE jobs SET status = 'failed' WHERE id = ?", (failed["id"],)
                )
            active, _ = queue.enqueue(URL, force=True)
            active_duplicate = None
            try:
                queue.retry(failed["id"])
            except InboundConflict as exc:
                active_duplicate = str(exc)
            with db.session_scope() as conn:
                conn.execute("UPDATE jobs SET status = 'cancelled' WHERE id = ?", (active["id"],))
            multi, _ = queue.enqueue(URL, title="Pack", urls=[URL, second], force=True)
            with db.session_scope() as conn:
                conn.execute(
                    "UPDATE jobs SET status = 'failed' WHERE id = ?", (multi["id"],)
                )
            (cfg.inbound_dir / "Pack").mkdir()
            resumed = queue.retry(multi["id"])
            return active_duplicate, resumed, (cfg.inbound_dir / "Pack").is_dir()
        finally:
            await client.aclose()

    active_duplicate, resumed, staging_exists = asyncio.run(scenario())
    assert active_duplicate == "URL is already active as job #2."
    assert resumed["id"] == 3 and resumed["status"] == "queued"
    assert resumed["title"] == "Pack" and resumed["urls"] == [URL, second]
    assert staging_exists is True


def test_retry_resumes_existing_gid_in_place(tmp_path, clean_env, fake_aria2: FakeAria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    source = _write_inbound(cfg, "file.zip", b"partial-data")
    fake_aria2.statuses["gid-old"] = _status(
        "gid-old",
        "complete",
        completed="100",
        directory=str(cfg.inbound_dir),
        files=[{"path": str(source)}],
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            job, _ = queue.enqueue(URL)
            items = [
                {
                    "url": URL,
                    "gid": "gid-old",
                    "status": "failed",
                    "total_bytes": 100,
                    "completed_bytes": 40,
                    "download_speed": 0,
                    "error": "boom",
                    "files": [],
                }
            ]
            with db.session_scope() as conn:
                conn.execute(
                    "UPDATE jobs SET status = 'failed', error = 'boom', gid = 'gid-old', "
                    "items = ?, total_bytes = 100, completed_bytes = 40 WHERE id = ?",
                    (json.dumps(items), job["id"]),
                )
            retried = queue.retry(job["id"])
            assert await queue.process_one() is True
            return job, retried, queue.list_jobs()[0]
        finally:
            await client.aclose()

    original, retried, done = asyncio.run(scenario())
    assert retried["id"] == original["id"]
    assert retried["items"][0]["completed_bytes"] == 40
    assert done["id"] == original["id"]
    assert done["status"] == "done" and done["gid"] == "gid-old"
    assert done["files"] == ["file.zip"]
    assert done["total_bytes"] == 100 and done["completed_bytes"] == 100
    assert not any(call["method"] == "aria2.addUri" for call in fake_aria2.calls)


def test_retry_with_missing_gid_readds_url_in_place(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    source = _write_inbound(cfg, "file.zip")
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(source)}],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            job, _ = queue.enqueue(URL)
            items = [
                {
                    "url": URL,
                    "gid": "gid-gone",
                    "status": "failed",
                    "total_bytes": 100,
                    "completed_bytes": 40,
                    "download_speed": 0,
                    "error": "boom",
                    "files": [],
                }
            ]
            with db.session_scope() as conn:
                conn.execute(
                    "UPDATE jobs SET status = 'failed', gid = 'gid-gone', items = ?, "
                    "total_bytes = 100, completed_bytes = 40 WHERE id = ?",
                    (json.dumps(items), job["id"]),
                )
            retried = queue.retry(job["id"])
            assert await queue.process_one() is True
            return job, retried, queue.list_jobs()[0]
        finally:
            await client.aclose()

    original, retried, done = asyncio.run(scenario())
    assert retried["id"] == original["id"]
    assert retried["gid"] == "gid-gone"
    assert done["id"] == original["id"]
    assert done["status"] == "done" and done["gid"] == "gid-1"
    assert done["files"] == ["file.zip"]
    add_calls = [c for c in fake_aria2.calls if c["method"] == "aria2.addUri"]
    assert [call["params"][0] for call in add_calls] == [[URL]]
    assert add_calls[0]["params"][1]["dir"] == str(cfg.inbound_dir)
    assert "check-integrity" not in add_calls[0]["params"][1]


def test_retry_stale_torrent_gid_checks_integrity_before_resuming(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    torrent_url = "https://example.org/TorrentName.torrent"
    folder = cfg.inbound_dir / "TorrentName"
    folder.mkdir(parents=True)
    source = folder / "part.bin"
    source.write_bytes(b"partial")
    fake_aria2.statuses["gid-gone"] = _status(
        "gid-gone",
        "removed",
        completed="40",
        directory=str(cfg.inbound_dir),
        files=[{"path": str(source)}],
    )
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(source)}],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            job, _ = queue.enqueue(
                torrent_url,
                title="TorrentName",
                platform="Arcade",
                kind="roms",
                group="04_RomsDirs",
            )
            items = [
                {
                    "url": torrent_url,
                    "gid": "gid-gone",
                    "status": "failed",
                    "total_bytes": 100,
                    "completed_bytes": 40,
                    "download_speed": 0,
                    "error": "boom",
                    "files": [],
                }
            ]
            with db.session_scope() as conn:
                conn.execute(
                    "UPDATE jobs SET status = 'failed', gid = 'gid-gone', items = ?, "
                    "total_bytes = 100, completed_bytes = 40 WHERE id = ?",
                    (json.dumps(items), job["id"]),
                )
            retried = queue.retry(job["id"])
            assert await queue.process_one() is True
            return retried, queue.list_jobs()[0]
        finally:
            await client.aclose()

    retried, done = asyncio.run(scenario())
    assert retried["id"] == done["id"] and done["status"] == "done"
    assert done["category_status"] == "done"
    add_calls = [c for c in fake_aria2.calls if c["method"] == "aria2.addUri"]
    assert len(add_calls) == 1
    options = add_calls[0]["params"][1]
    assert add_calls[0]["params"][0] == [torrent_url]
    assert options["check-integrity"] == "true"
    assert options["follow-torrent"] == "mem"
    assert options["dir"] == str(cfg.inbound_dir)


def test_retry_multi_url_skips_done_items_and_resumes_remaining(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    second = "https://example.org/second.zip"
    staging = cfg.inbound_dir / "Pack"
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(staging),
            files=[{"path": str(staging / "two.zip")}],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            job, _ = queue.enqueue(URL, title="Pack", urls=[URL, second])
            staging.mkdir(parents=True)
            (staging / "one.zip").write_bytes(b"one")
            (staging / "two.zip").write_bytes(b"two")
            items = [
                {
                    "url": URL,
                    "gid": "gid-done",
                    "status": "done",
                    "total_bytes": 100,
                    "completed_bytes": 100,
                    "download_speed": 0,
                    "error": None,
                    "files": ["Pack/one.zip"],
                },
                {
                    "url": second,
                    "gid": None,
                    "status": "failed",
                    "total_bytes": 100,
                    "completed_bytes": 0,
                    "download_speed": 0,
                    "error": "boom",
                    "files": [],
                },
            ]
            with db.session_scope() as conn:
                conn.execute(
                    "UPDATE jobs SET status = 'failed', items = ?, total_bytes = 200, "
                    "completed_bytes = 100 WHERE id = ?",
                    (json.dumps(items), job["id"]),
                )
            retried = queue.retry(job["id"])
            assert await queue.process_one() is True
            return job, retried, queue.list_jobs()[0]
        finally:
            await client.aclose()

    original, retried, done = asyncio.run(scenario())
    assert retried["id"] == original["id"]
    assert retried["items"][0]["status"] == "done"
    assert retried["items"][1]["status"] == "queued"
    assert done["id"] == original["id"] and done["status"] == "done"
    assert done["files"] == ["Pack/one.zip", "Pack/two.zip"]
    add_calls = [c for c in fake_aria2.calls if c["method"] == "aria2.addUri"]
    assert [call["params"][0] for call in add_calls] == [[second]]


def test_transient_database_lock_does_not_fail_download(
    tmp_path, clean_env, fake_aria2: FakeAria2, monkeypatch
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    source = _write_inbound(cfg, "file.zip")
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "active",
            completed="40",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(source)}],
        ),
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(source)}],
        ),
    )
    original_scope = jobqueue.session_scope
    lock = {"remaining": 2}

    class FlakyConnection:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql, parameters=()):
            if (
                lock["remaining"] > 0
                and isinstance(sql, str)
                and sql.startswith("UPDATE jobs SET status = 'running'")
            ):
                lock["remaining"] -= 1
                raise sqlite3.OperationalError("database is locked")
            return self._conn.execute(sql, parameters)

        def __getattr__(self, name):
            return getattr(self._conn, name)

    @contextmanager
    def flaky_scope():
        with original_scope() as conn:
            yield FlakyConnection(conn)

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queue.enqueue(URL)
            monkeypatch.setattr(jobqueue, "DB_LOCK_RETRY_DELAY", 0.001)
            monkeypatch.setattr(jobqueue, "session_scope", flaky_scope)
            assert await queue.process_one() is True
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    job = asyncio.run(scenario())
    assert lock["remaining"] == 0
    assert job["status"] == "done" and job["error"] is None
    assert job["files"] == ["file.zip"]


def test_enqueue_force_rules(tmp_path, clean_env, fake_aria2: FakeAria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    client = fake_aria2.client()
    queue = JobQueue(cfg, client)
    try:
        first, created = queue.enqueue(URL)
        assert created
        with db.session_scope() as conn:
            conn.execute("UPDATE jobs SET status = 'done' WHERE id = ?", (first["id"],))
        duplicate, created_dup = queue.enqueue(URL)
        assert not created_dup and duplicate["id"] == first["id"]
        forced, created_forced = queue.enqueue(URL, force=True)
        assert created_forced and forced["id"] != first["id"]
        active_dup, created_active_dup = queue.enqueue(URL, force=True)
        assert not created_active_dup and active_dup["id"] == forced["id"]
    finally:
        asyncio.run(client.aclose())


def test_process_one_completes_download(tmp_path, clean_env, fake_aria2: FakeAria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(cfg.inbound_dir / "file.zip")}],
        ),
    )

    async def scenario():
        client = fake_aria2.client(secret="rpc-secret")
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            job, created = queue.enqueue(URL, title="File")
            assert created
            assert await queue.process_one() is True
            assert await queue.process_one() is False
            return job, queue.list_jobs()[0]
        finally:
            await client.aclose()

    queued, done = asyncio.run(scenario())
    assert done["id"] == queued["id"] and done["status"] == "done"
    assert done["gid"] == "gid-1"
    assert done["total_bytes"] == 100 and done["completed_bytes"] == 100
    assert done["error"] is None
    assert done["files"] == ["file.zip"]
    assert done["started_at"] and done["finished_at"]
    add_call = next(c for c in fake_aria2.calls if c["method"] == "aria2.addUri")
    assert add_call["params"][0] == "token:rpc-secret"
    assert add_call["params"][2]["dir"] == str(cfg.inbound_dir)
    assert add_call["params"][2]["allow-overwrite"] == "false"
    assert add_call["params"][2]["auto-file-renaming"] == "true"
    assert add_call["params"][2]["file-allocation"] == "none"


def test_process_one_marks_aria2_failure(tmp_path, clean_env, fake_aria2: FakeAria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    fake_aria2.method_errors["aria2.addUri"] = {"code": 1, "message": "download failed"}

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queue.enqueue(URL)
            assert await queue.process_one() is True
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["status"] == "failed"
    assert "download failed" in job["error"]
    assert job["gid"] is None and job["finished_at"]


def test_process_one_records_progress_then_error(tmp_path, clean_env, fake_aria2: FakeAria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    fake_aria2.script(
        "gid-1",
        _status("gid-1", "active", completed="40"),
        _status("gid-1", "error", completed="40", errorCode="13", errorMessage="download aborted"),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queue.enqueue(URL)
            await queue.process_one()
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["status"] == "failed"
    assert job["total_bytes"] == 100 and job["completed_bytes"] == 40
    assert job["error"] == "aria2 error 13: download aborted"


def test_process_one_maps_removed_to_cancelled(tmp_path, clean_env, fake_aria2: FakeAria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    fake_aria2.script("gid-1", _status("gid-1", "removed"))

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queue.enqueue(URL)
            await queue.process_one()
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["status"] == "cancelled"
    assert job["error"] == "removed from aria2"


def test_recover_reattaches_existing_gid(tmp_path, clean_env, fake_aria2: FakeAria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    fake_aria2.statuses["gid-old"] = _status(
        "gid-old",
        "complete",
        completed="100",
        directory=str(cfg.inbound_dir),
        files=[{"path": str(cfg.inbound_dir / "old.zip")}],
    )
    with db.session_scope() as conn:
        conn.execute(
            "INSERT INTO jobs (url, status, gid, created_at, started_at) "
            "VALUES (?, 'running', 'gid-old', 'x', 'y')",
            (URL,),
        )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            assert queue.recover() == 1
            recovered = queue.list_jobs()[0]
            assert recovered["status"] == "queued" and recovered["gid"] == "gid-old"
            assert await queue.process_one() is True
            return recovered, queue.list_jobs()[0]
        finally:
            await client.aclose()

    recovered, done = asyncio.run(scenario())
    assert recovered["gid"] == "gid-old"
    assert done["status"] == "done" and done["gid"] == "gid-old"
    assert done["files"] == ["old.zip"]
    assert not any(c["method"] == "aria2.addUri" for c in fake_aria2.calls)


def test_recover_readds_when_gid_is_gone(tmp_path, clean_env, fake_aria2: FakeAria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(cfg.inbound_dir / "file.zip")}],
        ),
    )
    with db.session_scope() as conn:
        conn.execute(
            "INSERT INTO jobs (url, status, gid, created_at) "
            "VALUES (?, 'running', 'gid-gone', 'x')",
            (URL,),
        )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queue.recover()
            assert await queue.process_one() is True
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["status"] == "done" and job["gid"] == "gid-1"
    assert any(c["method"] == "aria2.addUri" for c in fake_aria2.calls)


def test_background_worker_drains_queue(tmp_path, clean_env, fake_aria2: FakeAria2, monkeypatch):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    monkeypatch.setattr("app.jobqueue.POLL_INTERVAL", 0.001)
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(cfg.inbound_dir / "file.zip")}],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client)
        await queue.start()
        try:
            queue.enqueue(URL)
            for _ in range(200):
                if queue.list_jobs()[0]["status"] == "done":
                    break
                await asyncio.sleep(0.01)
            return queue.list_jobs()[0]
        finally:
            await queue.stop()
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["status"] == "done"


def test_done_discards_unsafe_file_paths(tmp_path, clean_env, fake_aria2: FakeAria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    inbound = cfg.inbound_dir
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(inbound),
            files=[
                {"path": str(inbound / "good.zip")},
                {"path": "/etc/passwd"},
                {"path": str(inbound / ".." / "escape.zip")},
                {"path": str(inbound / "nested" / "inner.zip")},
            ],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queue.enqueue(URL)
            await queue.process_one()
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["status"] == "done"
    assert job["files"] == ["good.zip", "nested/inner.zip"]


def test_done_keeps_underscore_and_dot_files(tmp_path, clean_env, fake_aria2: FakeAria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    inbound = cfg.inbound_dir
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(inbound),
            files=[
                {"path": str(inbound / "_name.zip")},
                {"path": str(inbound / ".hidden.7z")},
                {"path": str(inbound / "sub" / "_x.bin")},
            ],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queue.enqueue(URL)
            await queue.process_one()
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["status"] == "done"
    assert job["files"] == ["_name.zip", ".hidden.7z", "sub/_x.bin"]


def test_done_converts_from_aria2_directory(tmp_path, clean_env, fake_aria2: FakeAria2):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory="/aria2-mount/_inbound",
            files=[{"path": "/aria2-mount/_inbound/file.zip"}],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queue.enqueue(URL)
            await queue.process_one()
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["status"] == "done"
    assert job["files"] == ["file.zip"]


def test_auto_categorization_fetches_guide_url(
    tmp_path, clean_env, fake_aria2: FakeAria2, monkeypatch
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    source = _write_inbound(cfg, "guide.img")
    guide_url = "https://guides.example/guides/getting-started/"
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(source)}],
        ),
    )

    async def fake_fetch(url, *, transport=None):
        assert url == guide_url
        return "# Getting started\n\nWrite the card."

    monkeypatch.setattr(guides, "fetch_guide_text", fake_fetch)

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queue.enqueue(
                URL,
                platform="Pi400",
                kind="device_image",
                group="11_Device_Images",
                guide_url=guide_url,
            )
            await queue.process_one()
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["status"] == "done" and job["category_status"] == "done"
    assert job["guide_url"] == guide_url
    target = cfg.archive_root / "11_Device_Images" / "Pi400" / "guide"
    assert (target / "GETTING_STARTED.txt").read_text(encoding="utf-8") == (
        "# Getting started\n\nWrite the card."
    )
    meta = sidecar.read_meta(target)
    assert meta["getting_started"]["url"] == guide_url
    assert meta["getting_started"]["file"] == "GETTING_STARTED.txt"
    with db.session_scope() as conn:
        row = conn.execute(
            "SELECT has_guide FROM entries WHERE path = '11_Device_Images/Pi400/guide'"
        ).fetchone()
    assert row["has_guide"] == 1


def test_guide_fetch_failure_keeps_download_and_source_url(
    tmp_path, clean_env, fake_aria2: FakeAria2, monkeypatch
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    source = _write_inbound(cfg, "guide.img")
    guide_url = "https://guides.example/guides/getting-started/"
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(source)}],
        ),
    )

    async def fail_fetch(url, *, transport=None):
        raise guides.GuideFetchError("guide URL returned HTTP 503")

    monkeypatch.setattr(guides, "fetch_guide_text", fail_fetch)

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queue.enqueue(
                URL,
                platform="Pi400",
                kind="device_image",
                group="11_Device_Images",
                guide_url=guide_url,
            )
            await queue.process_one()
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["status"] == "done" and job["category_status"] == "done"
    assert job["error"] is None and job["category_error"] is None
    target = cfg.archive_root / "11_Device_Images" / "Pi400" / "guide"
    assert not (target / "GETTING_STARTED.txt").exists()
    meta = sidecar.read_meta(target)
    assert meta["getting_started"]["url"] == guide_url
    assert meta["getting_started"]["file"] is None


def test_enqueue_stores_target_device_only_with_category(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    client = fake_aria2.client()
    queue = JobQueue(cfg, client)
    try:
        job, created = queue.enqueue(
            URL,
            platform="Amiga",
            kind="device_image",
            group="11_Device_Images",
            target_device="  Pi400  ",
        )
        assert created and job["target_device"] == "Pi400"
        plain, created_plain = queue.enqueue("https://example.org/plain.zip")
        assert created_plain and plain["target_device"] is None
        with pytest.raises(InboundValidationError):
            queue.enqueue(
                "https://example.org/device-only.zip",
                target_device="Pi400",
            )
        assert len(queue.list_jobs()) == 2
    finally:
        asyncio.run(client.aclose())


def test_auto_categorization_uses_explicit_target_device(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    source = _write_inbound(cfg, "boot.img")
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(source)}],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queued, created = queue.enqueue(
                URL,
                title="Boot Image",
                platform="Amiga",
                kind="device_image",
                group="11_Device_Images",
                target_device="pi400",
            )
            assert created and queued["target_device"] == "pi400"
            assert await queue.process_one() is True
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    done = asyncio.run(scenario())
    assert done["category_status"] == "done"
    assert done["category_path"] == "11_Device_Images/Amiga/boot"
    assert done["target_device"] == "pi400"
    target = cfg.archive_root / "11_Device_Images" / "Amiga" / "boot"
    assert sidecar.read_meta(target)["target_device"] == "pi400"
    with db.session_scope() as conn:
        row = conn.execute(
            "SELECT target_device FROM entries "
            "WHERE path = '11_Device_Images/Amiga/boot'"
        ).fetchone()
    assert row["target_device"] == "pi400"


def test_enqueue_multi_url_validation_and_folder_conflict(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    client = fake_aria2.client()
    queue = JobQueue(cfg, client)
    second = "https://example.org/second.zip"
    try:
        with pytest.raises(InboundValidationError, match="title is required"):
            queue.enqueue(URL, urls=[URL, second])
        with pytest.raises(InboundValidationError, match="safe folder name"):
            queue.enqueue(URL, title="../escape", urls=[URL, second])
        with pytest.raises(InboundValidationError, match="duplicate url"):
            queue.enqueue(URL, title="Pack", urls=[URL, URL])
        cfg.inbound_dir.mkdir(parents=True, exist_ok=True)
        (cfg.inbound_dir / "Taken").mkdir()
        with pytest.raises(InboundConflict, match="already exists"):
            queue.enqueue(URL, title="Taken", urls=[URL, second])
        assert queue.list_jobs() == []
    finally:
        asyncio.run(client.aclose())


def test_multi_url_job_downloads_sequentially_and_auto_categorizes(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    second = "https://example.org/second.zip"
    staging = cfg.inbound_dir / "Multi Pack"
    fake_aria2.file_names = ["one.zip", "two.zip"]
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "active",
            completed="40",
            directory=str(staging),
            files=[{"path": str(staging / "one.zip")}],
        ),
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(staging),
            files=[{"path": str(staging / "one.zip")}],
        ),
    )
    fake_aria2.script(
        "gid-2",
        _status(
            "gid-2",
            "complete",
            completed="100",
            directory=str(staging),
            files=[{"path": str(staging / "two.zip")}],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queued, created = queue.enqueue(
                URL,
                title="Multi Pack",
                urls=[URL, second],
                platform="Amiga",
                kind="collection",
                group="01_Collections",
            )
            assert created and queued["urls"] == [URL, second]
            staging.mkdir()
            (staging / "one.zip").write_bytes(b"one")
            (staging / "two.zip").write_bytes(b"two")
            assert await queue.process_one() is True
            return queued, queue.list_jobs()[0]
        finally:
            await client.aclose()

    queued, done = asyncio.run(scenario())
    assert done["id"] == queued["id"] and done["status"] == "done"
    assert done["urls"] == [URL, second] and done["url"] == URL
    assert done["total_bytes"] == 200 and done["completed_bytes"] == 200
    assert done["files"] == ["Multi Pack/one.zip", "Multi Pack/two.zip"]
    assert done["gid"] == "gid-2"
    assert done["category_status"] == "done"
    assert done["category_path"] == "01_Collections/Amiga/Multi Pack"
    target = cfg.archive_root / "01_Collections" / "Amiga" / "Multi Pack"
    assert (target / "one.zip").read_bytes() == b"one"
    assert (target / "two.zip").read_bytes() == b"two"
    assert not staging.exists()
    meta = sidecar.read_meta(target)
    assert meta["title"] == "Multi Pack" and meta["packaging"] == "folder"
    assert meta["source"]["url"] is None
    add_calls = [c for c in fake_aria2.calls if c["method"] == "aria2.addUri"]
    assert [call["params"][0] for call in add_calls] == [[URL], [second]]
    second_add = fake_aria2.calls.index(add_calls[1])
    first_poll = next(
        i
        for i, call in enumerate(fake_aria2.calls)
        if call["method"] == "aria2.tellStatus" and call["params"] == ["gid-1"]
    )
    assert first_poll < second_add


def test_transport_error_retries_until_aria2_recovers(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    source = _write_inbound(cfg, "file.zip", b"partial-data")
    fake_aria2.method_transport_failures["aria2.tellStatus"] = [
        httpx.ConnectError("aria2 briefly down"),
        httpx.ConnectError("aria2 briefly down"),
    ]
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(source)}],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(
            cfg,
            client,
            poll_interval=0.001,
            transport_retry_timeout=1.0,
            transport_retry_interval=0.001,
        )
        try:
            queue.enqueue(URL)
            assert await queue.process_one() is True
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["status"] == "done"
    assert job["files"] == ["file.zip"]
    assert source.read_bytes() == b"partial-data"
    tell_calls = [c for c in fake_aria2.calls if c["method"] == "aria2.tellStatus"]
    assert len(tell_calls) >= 4
    assert not [c for c in fake_aria2.calls if c["method"] == "aria2.forceRemove"]


def test_transport_error_timeout_fails_without_deleting_partial_file(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    source = _write_inbound(cfg, "file.zip", b"partial-data")
    fake_aria2.method_transport_errors["aria2.tellStatus"] = httpx.ConnectError("aria2 down")

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(
            cfg,
            client,
            poll_interval=0.001,
            transport_retry_timeout=0.03,
            transport_retry_interval=0.005,
        )
        try:
            queue.enqueue(URL)
            assert await queue.process_one() is True
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["status"] == "failed"
    assert "aria2 request failed: aria2 down" in job["error"]
    assert job["files"] == [] and job["category_status"] is None
    assert source.read_bytes() == b"partial-data"
    tell_calls = [c for c in fake_aria2.calls if c["method"] == "aria2.tellStatus"]
    assert len(tell_calls) >= 2
    remove_calls = [c for c in fake_aria2.calls if c["method"] == "aria2.forceRemove"]
    assert [c["params"] for c in remove_calls] == [["gid-1"]]


def test_transport_error_stops_remaining_items_and_removes_gid(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    second = "https://example.org/second.zip"
    fake_aria2.method_errors["aria2.tellStatus"] = {"code": 1, "message": "rpc down"}

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queue.enqueue(URL, title="Pack", urls=[URL, second])
            assert await queue.process_one() is True
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["status"] == "failed"
    assert f"{URL}: aria2 error 1: rpc down" in job["error"]
    assert second not in job["error"]
    assert job["files"] == [] and job["category_status"] is None
    add_calls = [c for c in fake_aria2.calls if c["method"] == "aria2.addUri"]
    assert [c["params"][0] for c in add_calls] == [[URL]]
    remove_calls = [c for c in fake_aria2.calls if c["method"] == "aria2.forceRemove"]
    assert [c["params"] for c in remove_calls] == [["gid-1"]]


def test_missing_gid_http_400_clears_pending_removal_and_unblocks_worker(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    source = _write_inbound(cfg, "file.zip")
    fake_aria2.method_error_status = 400
    fake_aria2.method_errors["aria2.forceRemove"] = {
        "code": 1,
        "message": "GID gid-gone is not found",
    }
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(source)}],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queue._pending_removals.add("gid-gone")
            flushed = await queue._flush_pending_removals()
            pending = set(queue._pending_removals)
            queue.enqueue(URL)
            processed = await queue.process_one()
            return flushed, pending, processed, queue.list_jobs()[0]
        finally:
            await client.aclose()

    flushed, pending, processed, job = asyncio.run(scenario())
    assert flushed is True and pending == set()
    assert processed is True
    assert job["status"] == "done" and job["files"] == ["file.zip"]


def test_failed_cleanup_blocks_until_force_remove_recovers(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    fake_aria2.method_errors["aria2.tellStatus"] = {"code": 1, "message": "rpc timeout"}
    fake_aria2.method_transport_errors["aria2.forceRemove"] = httpx.ConnectError("aria2 down")

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queue.enqueue(URL, title="Pack", urls=[URL, "https://example.org/second.zip"])
            assert await queue.process_one() is True
            blocked = not await queue._flush_pending_removals()
            pending = set(queue._pending_removals)
            fake_aria2.method_transport_errors.pop("aria2.forceRemove", None)
            recovered = await queue._flush_pending_removals()
            return blocked, pending, recovered, set(queue._pending_removals)
        finally:
            await client.aclose()

    blocked, pending, recovered, remaining = asyncio.run(scenario())
    assert blocked is True and pending == {"gid-1"}
    assert recovered is True and remaining == set()
    assert "gid-1" not in fake_aria2.statuses


def test_multi_url_job_continues_after_one_failure_and_keeps_folder(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    second = "https://example.org/second.zip"
    staging = cfg.inbound_dir / "Partial Pack"
    fake_aria2.file_names = ["one.zip", "two.zip"]
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(staging),
            files=[{"path": str(staging / "one.zip")}],
        ),
    )
    fake_aria2.script(
        "gid-2",
        _status(
            "gid-2",
            "error",
            completed="0",
            directory=str(staging),
            errorCode="13",
            errorMessage="download aborted",
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queue.enqueue(
                URL,
                title="Partial Pack",
                urls=[URL, second],
                platform="Amiga",
                kind="collection",
                group="01_Collections",
            )
            staging.mkdir()
            (staging / "one.zip").write_bytes(b"one")
            assert await queue.process_one() is True
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    job = asyncio.run(scenario())
    assert job["status"] == "failed"
    assert job["error"] == f"{second}: aria2 error 13: download aborted"
    assert job["files"] == []
    assert job["category_status"] is None and job["category_path"] is None
    assert (staging / "one.zip").is_file()
    target = cfg.archive_root / "01_Collections" / "Amiga" / "Partial Pack"
    assert not target.exists()
    assert len([c for c in fake_aria2.calls if c["method"] == "aria2.addUri"]) == 2


def test_magnet_job_downloads_torrent_folder_and_categorizes(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    magnet = "magnet:?xt=urn:btih:" + "a" * 40 + "&dn=MAME%200.289%20ROMs%20%28split%29"
    folder = cfg.inbound_dir / "MAME 0.289 ROMs (split)"
    roms = folder / "roms"
    fake_aria2.file_name = "MAME 0.289 ROMs (split)/roms/a.zip"
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[
                {"path": str(roms / "a.zip")},
                {"path": str(roms / "b.zip")},
            ],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queued, created = queue.enqueue(
                magnet,
                title="MAME 0.289 ROMs (split)",
                platform="Arcade",
                kind="roms",
                group="04_RomsDirs",
            )
            assert created and queued["urls"] == [magnet]
            roms.mkdir(parents=True)
            (roms / "a.zip").write_bytes(b"a")
            (roms / "b.zip").write_bytes(b"b")
            assert await queue.process_one() is True
            return queued, queue.list_jobs()[0]
        finally:
            await client.aclose()

    queued, done = asyncio.run(scenario())
    assert done["id"] == queued["id"] and done["status"] == "done"
    assert done["category_status"] == "done"
    assert done["category_path"] == "04_RomsDirs/Arcade/MAME 0.289 ROMs (split)"
    assert done["files"] == [
        "MAME 0.289 ROMs (split)/roms/a.zip",
        "MAME 0.289 ROMs (split)/roms/b.zip",
    ]
    assert not folder.exists()
    target = cfg.archive_root / "04_RomsDirs" / "Arcade" / "MAME 0.289 ROMs (split)"
    assert (target / "roms" / "a.zip").read_bytes() == b"a"
    assert (target / "roms" / "b.zip").read_bytes() == b"b"
    meta = sidecar.read_meta(target)
    assert meta["title"] == "MAME 0.289 ROMs (split)"
    assert meta["source"]["url"] == magnet and meta["packaging"] == "folder"
    add_call = next(c for c in fake_aria2.calls if c["method"] == "aria2.addUri")
    options = add_call["params"][1]
    assert call_options_torrent(options)


def call_options_torrent(options: dict[str, str]) -> bool:
    return options.get("seed-time") == "0" and options.get("bt-save-metadata") == "false"


def test_followed_magnet_download_tracks_child_gid_and_categorizes(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    magnet = "magnet:?xt=urn:btih:" + "a" * 40 + "&dn=MAME%200.289%20ROMs%20%28split%29"
    folder = cfg.inbound_dir / "MAME 0.289 ROMs (split)"
    roms = folder / "roms"
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            total="2097152",
            completed="2097152",
            directory=str(cfg.inbound_dir),
            files=[],
            **{"followedBy": ["gid-2"]},
        ),
    )
    fake_aria2.script(
        "gid-2",
        _status(
            "gid-2",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(roms / "a.zip")}],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queued, created = queue.enqueue(
                magnet,
                title="MAME 0.289 ROMs (split)",
                platform="Arcade",
                kind="roms",
                group="04_RomsDirs",
            )
            assert created
            roms.mkdir(parents=True)
            (roms / "a.zip").write_bytes(b"a")
            assert await queue.process_one() is True
            return queued, queue.list_jobs()[0]
        finally:
            await client.aclose()

    queued, done = asyncio.run(scenario())
    assert done["id"] == queued["id"] and done["status"] == "done"
    assert done["gid"] == "gid-2"
    assert done["files"] == ["MAME 0.289 ROMs (split)/roms/a.zip"]
    assert done["category_status"] == "done"
    assert done["category_path"] == "04_RomsDirs/Arcade/MAME 0.289 ROMs (split)"
    target = cfg.archive_root / "04_RomsDirs" / "Arcade" / "MAME 0.289 ROMs (split)"
    assert (target / "roms" / "a.zip").read_bytes() == b"a"
    assert sidecar.read_meta(target)["source"]["url"] == magnet


def test_torrent_url_job_uses_memory_follow_and_categorizes(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    torrent_url = "https://example.org/MAME.torrent"
    folder = cfg.inbound_dir / "Torrent Pack"
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(cfg.inbound_dir),
            files=[{"path": str(folder / "a.zip")}],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            queued, created = queue.enqueue(
                torrent_url,
                title="Torrent Pack",
                platform="Arcade",
                kind="roms",
                group="04_RomsDirs",
            )
            assert created and queued["urls"] == [torrent_url]
            folder.mkdir(parents=True)
            (folder / "a.zip").write_bytes(b"a")
            assert await queue.process_one() is True
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    done = asyncio.run(scenario())
    assert done["status"] == "done" and done["category_status"] == "done"
    assert done["category_path"] == "04_RomsDirs/Arcade/Torrent Pack"
    assert done["files"] == ["Torrent Pack/a.zip"]
    target = cfg.archive_root / "04_RomsDirs" / "Arcade" / "Torrent Pack"
    assert (target / "a.zip").read_bytes() == b"a"
    assert sidecar.read_meta(target)["source"]["url"] == torrent_url
    options = next(
        c for c in fake_aria2.calls if c["method"] == "aria2.addUri"
    )["params"][1]
    assert options["follow-torrent"] == "mem"
    assert options["seed-time"] == "0"
    assert options["bt-save-metadata"] == "false"


def test_multi_url_recovery_skips_completed_items_and_resumes(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    second = "https://example.org/second.zip"
    staging = cfg.inbound_dir / "Resume Pack"
    fake_aria2.file_names = ["two.zip"]
    fake_aria2.script(
        "gid-1",
        _status(
            "gid-1",
            "complete",
            completed="100",
            directory=str(staging),
            files=[{"path": str(staging / "two.zip")}],
        ),
    )

    async def scenario():
        client = fake_aria2.client()
        queue = JobQueue(cfg, client, poll_interval=0.001)
        try:
            job, _ = queue.enqueue(URL, title="Resume Pack", urls=[URL, second])
            staging.mkdir(parents=True)
            (staging / "one.zip").write_bytes(b"one")
            (staging / "two.zip").write_bytes(b"two")
            items = [
                {
                    "url": URL,
                    "gid": "gid-done",
                    "status": "done",
                    "total_bytes": 3,
                    "completed_bytes": 3,
                    "error": None,
                    "files": ["Resume Pack/one.zip"],
                },
                {
                    "url": second,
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
                    "UPDATE jobs SET status = 'running', items = ? WHERE id = ?",
                    (json.dumps(items), job["id"]),
                )
            assert queue.recover() == 1
            assert await queue.process_one() is True
            return queue.list_jobs()[0]
        finally:
            await client.aclose()

    done = asyncio.run(scenario())
    assert done["status"] == "done"
    assert done["files"] == ["Resume Pack/one.zip", "Resume Pack/two.zip"]
    assert done["total_bytes"] == 103 and done["completed_bytes"] == 103
    add_calls = [c for c in fake_aria2.calls if c["method"] == "aria2.addUri"]
    assert [call["params"][0] for call in add_calls] == [[second]]


def test_hide_unhide_and_hide_finished_keep_job_rows(
    tmp_path, clean_env, fake_aria2: FakeAria2
):
    cfg = _settings(tmp_path)
    db.init_db(cfg.db_path)
    client = fake_aria2.client()
    queue = JobQueue(cfg, client)
    try:
        done, _ = queue.enqueue("https://example.org/done.zip", title="Done")
        pending, _ = queue.enqueue(
            "https://example.org/pending.zip",
            title="Pending",
            platform="Amiga",
            kind="collection",
            group="01_Collections",
        )
        failed, _ = queue.enqueue("https://example.org/failed.zip", title="Failed")
        with db.session_scope() as conn:
            conn.execute(
                "UPDATE jobs SET status = 'done', total_bytes = 100, completed_bytes = 100, "
                "files = '[\"done.zip\"]', items = ? WHERE id = ?",
                (
                    json.dumps(
                        [
                            {
                                "url": "https://example.org/done.zip",
                                "gid": "g1",
                                "status": "done",
                                "total_bytes": 100,
                                "completed_bytes": 100,
                                "error": None,
                                "files": ["done.zip"],
                            }
                        ]
                    ),
                    done["id"],
                ),
            )
            conn.execute(
                "UPDATE jobs SET status = 'done', category_status = 'pending' WHERE id = ?",
                (pending["id"],),
            )
            conn.execute(
                "UPDATE jobs SET status = 'failed' WHERE id = ?", (failed["id"],)
            )

        visible = queue.list_jobs()
        assert {job["title"] for job in visible} == {"Done", "Pending", "Failed"}
        assert next(job for job in visible if job["title"] == "Done")["hidden_at"] is None
        assert next(job for job in visible if job["title"] == "Done")["items"][0]["url"] == (
            "https://example.org/done.zip"
        )

        assert queue.hide(pending["id"]) is False
        assert queue.hide(failed["id"]) is False
        assert queue.hide(done["id"]) is True
        assert queue.hide(done["id"]) is False
        from app.inbound import _load_done_sources

        assert "done.zip" in _load_done_sources()
        hidden = queue.list_jobs(include_hidden=True)
        assert len(hidden) == 3
        hidden_done = next(job for job in hidden if job["id"] == done["id"])
        assert hidden_done["hidden_at"] is not None
        only_hidden = queue.list_jobs(only_hidden=True)
        assert [job["id"] for job in only_hidden] == [done["id"]]
        assert only_hidden[0]["hidden_at"] is not None
        assert done["id"] not in {job["id"] for job in queue.list_jobs()}
        with db.session_scope() as conn:
            row = conn.execute(
                "SELECT status, hidden_at FROM jobs WHERE id = ?", (done["id"],)
            ).fetchone()
        assert row["status"] == "done" and row["hidden_at"] is not None

        assert queue.unhide(done["id"]) is True
        assert queue.unhide(done["id"]) is False
        assert done["id"] in {job["id"] for job in queue.list_jobs()}

        with db.session_scope() as conn:
            conn.execute(
                "UPDATE jobs SET category_status = 'done' WHERE id = ?", (pending["id"],)
            )
        assert queue.hide_finished() == 2
        remaining = queue.list_jobs()
        assert [job["id"] for job in remaining] == [failed["id"]]
        assert queue.hide_finished() == 0

        duplicate, created = queue.enqueue("https://example.org/done.zip")
        assert created is False and duplicate["id"] == done["id"]
        forced, created_forced = queue.enqueue(
            "https://example.org/done.zip", force=True
        )
        assert created_forced is True and forced["id"] != done["id"]
        assert len(queue.list_jobs(include_hidden=True)) == 4
    finally:
        asyncio.run(client.aclose())
