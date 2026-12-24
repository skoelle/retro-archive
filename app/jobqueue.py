# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""DB-backed job queue with a single download worker."""
from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from typing import Any

from .aria2 import Aria2Client
from .config import Settings
from .db import session_scope, utc_iso
from .models import (
    ACTIVE_JOB_STATUSES,
    DUPLICATE_JOB_STATUSES,
    JOB_COLUMNS,
    job_to_dict,
)
from .runner import POLL_INTERVAL, TERMINAL_STATUSES, JobProgress, run_job

log = logging.getLogger(__name__)
WAKEUP_TIMEOUT = 2.0
_JOB_SELECT = f"SELECT {', '.join(JOB_COLUMNS)} FROM jobs"


class JobQueue:
    def __init__(
        self,
        settings: Settings,
        client: Aria2Client,
        poll_interval: float | None = None,
    ) -> None:
        self.settings = settings
        self.client = client
        self.poll_interval = POLL_INTERVAL if poll_interval is None else poll_interval
        self._wakeup = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self.recover()
        self._task = asyncio.create_task(self._worker(), name="download-worker")

    async def stop(self) -> None:
        self._loop = None
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    def notify(self) -> None:
        """Wake the worker after a new job was added."""
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._wakeup.set)

    def recover(self) -> int:
        """Requeue jobs left in 'running' after a restart (GID kept for reattach)."""
        with session_scope() as conn:
            cur = conn.execute(
                "UPDATE jobs SET status = 'queued', started_at = NULL WHERE status = 'running'"
            )
            count = cur.rowcount
        if count:
            log.info("recovered %d running job(s)", count)
        return count

    def enqueue(
        self, url: str, title: str = "", note: str = "", force: bool = False
    ) -> tuple[dict[str, Any], bool]:
        """Add a job, or return the existing duplicate unless force allows a finished URL."""
        created = False
        with session_scope() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = self._find_duplicate(conn, url, force)
            if row is None:
                try:
                    cur = conn.execute(
                        "INSERT INTO jobs (url, title, note, status, created_at) "
                        "VALUES (?, ?, ?, 'queued', ?)",
                        (url, title, note, utc_iso()),
                    )
                except sqlite3.IntegrityError:
                    row = self._find_duplicate(conn, url, force)
                    if row is None:
                        raise
                else:
                    created = True
                    row = conn.execute(
                        f"{_JOB_SELECT} WHERE id = ?", (cur.lastrowid,)
                    ).fetchone()
            if row is None:
                raise RuntimeError("inserted job not found")
            job = job_to_dict(row)
        if created:
            self.notify()
        return job, created

    @staticmethod
    def _find_duplicate(
        conn: sqlite3.Connection, url: str, force: bool
    ) -> sqlite3.Row | None:
        statuses = ACTIVE_JOB_STATUSES if force else DUPLICATE_JOB_STATUSES
        placeholders = ", ".join("?" for _ in statuses)
        return conn.execute(
            f"{_JOB_SELECT} WHERE url = ? AND status IN ({placeholders}) "
            "ORDER BY id LIMIT 1",
            (url, *statuses),
        ).fetchone()

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with session_scope() as conn:
            rows = conn.execute(
                f"{_JOB_SELECT} ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [job_to_dict(row) for row in rows]

    def _claim_next(self) -> dict[str, Any] | None:
        with session_scope() as conn:
            row = conn.execute(
                "SELECT id FROM jobs WHERE status = 'queued' ORDER BY id LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            cur = conn.execute(
                "UPDATE jobs SET status = 'running', started_at = COALESCE(started_at, ?) "
                "WHERE id = ? AND status = 'queued'",
                (utc_iso(), row["id"]),
            )
            if cur.rowcount == 0:
                return None
            claimed = conn.execute(f"{_JOB_SELECT} WHERE id = ?", (row["id"],)).fetchone()
        return job_to_dict(claimed) if claimed is not None else None

    async def process_one(self) -> bool:
        """Run the next queued job, if any. Returns True when a job was processed."""
        job = self._claim_next()
        if job is None:
            return False
        log.info("started job %s", job["id"])
        try:
            async for progress in run_job(
                self.client,
                job["url"],
                self.settings.inbound_dir,
                gid=job["gid"],
                interval=self.poll_interval,
            ):
                self._persist(job["id"], progress)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.exception("job %s crashed", job["id"])
            self._persist(
                job["id"],
                JobProgress(status="failed", gid=job["gid"], error=f"internal error: {exc}"),
            )
        return True

    def _persist(self, job_id: int, progress: JobProgress) -> None:
        now = utc_iso()
        files_json = json.dumps(list(progress.files)) if progress.status == "done" else "[]"
        with session_scope() as conn:
            if progress.status in TERMINAL_STATUSES:
                conn.execute(
                    "UPDATE jobs SET status = ?, gid = COALESCE(?, gid), total_bytes = ?, "
                    "completed_bytes = ?, error = ?, files = ?, finished_at = ?, "
                    "started_at = COALESCE(started_at, ?) WHERE id = ?",
                    (
                        progress.status,
                        progress.gid,
                        progress.total_bytes,
                        progress.completed_bytes,
                        progress.error,
                        files_json,
                        now,
                        now,
                        job_id,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE jobs SET status = ?, gid = COALESCE(?, gid), total_bytes = ?, "
                    "completed_bytes = ?, error = NULL, started_at = COALESCE(started_at, ?) "
                    "WHERE id = ?",
                    (
                        progress.status,
                        progress.gid,
                        progress.total_bytes,
                        progress.completed_bytes,
                        now,
                        job_id,
                    ),
                )

    async def _worker(self) -> None:
        while True:
            self._wakeup.clear()
            try:
                processed = await self.process_one()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("download worker iteration failed")
                processed = False
            if processed:
                continue
            try:
                await asyncio.wait_for(self._wakeup.wait(), timeout=WAKEUP_TIMEOUT)
            except TimeoutError:
                pass
