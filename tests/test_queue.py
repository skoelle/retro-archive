# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import asyncio
from pathlib import Path

from app import db
from app.config import Settings
from app.jobqueue import JobQueue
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
