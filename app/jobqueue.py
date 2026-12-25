# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""DB-backed job queue with a single download worker."""
from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from typing import Any

from . import guides
from .aria2 import Aria2Client
from .config import Settings, ensure_inbound_dir
from .db import session_scope, utc_iso
from .inbound import (
    InboundError,
    InboundValidationError,
    categorize_item,
    normalize_category,
    normalize_target_device,
)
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
        self,
        url: str,
        title: str = "",
        note: str = "",
        force: bool = False,
        *,
        platform: str | None = None,
        kind: str | None = None,
        group: str | None = None,
        guide_url: str = "",
        target_device: str = "",
    ) -> tuple[dict[str, Any], bool]:
        """Add a job, or return the existing duplicate unless force allows a finished URL."""
        category = normalize_category(platform, kind, group)
        clean_device = normalize_target_device(target_device)
        if category is None and clean_device:
            raise InboundValidationError("target_device requires platform, kind and group")
        category_group = category[2] if category else None
        category_platform = category[0] if category else None
        category_kind = category[1] if category else None
        category_device = clean_device if category else None
        category_status = "pending" if category else None
        ensure_inbound_dir(self.settings)
        created = False
        with session_scope() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = self._find_duplicate(conn, url, force)
            if row is None:
                try:
                    cur = conn.execute(
                        "INSERT INTO jobs (url, title, note, guide_url, status, created_at, "
                        "category_group, category_platform, category_kind, "
                        "category_target_device, category_status) "
                        "VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?)",
                        (
                            url,
                            title,
                            note,
                            guide_url,
                            utc_iso(),
                            category_group,
                            category_platform,
                            category_kind,
                            category_device,
                            category_status,
                        ),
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

    def dismiss(self, job_id: int) -> bool:
        """Delete a failed or cancelled job row; never touches files or other statuses."""
        with session_scope() as conn:
            cur = conn.execute(
                "DELETE FROM jobs WHERE id = ? AND status IN ('failed', 'cancelled')",
                (job_id,),
            )
            removed = cur.rowcount > 0
        if removed:
            log.info("dismissed job %s", job_id)
        return removed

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
        await self._categorize_job(job["id"])
        return True

    @staticmethod
    def _result_items(files: list[str]) -> list[str]:
        items: list[str] = []
        for relative in files:
            top = relative.split("/", 1)[0]
            if top and top not in items:
                items.append(top)
        return items

    def _finish_category(
        self,
        job_id: int,
        *,
        status: str,
        path: str | None = None,
        error: str | None = None,
    ) -> None:
        with session_scope() as conn:
            conn.execute(
                "UPDATE jobs SET category_status = ?, category_path = ?, category_error = ? "
                "WHERE id = ? AND category_status = 'pending'",
                (status, path, error, job_id),
            )

    async def _categorize_job(self, job_id: int) -> bool:
        with session_scope() as conn:
            row = conn.execute(f"{_JOB_SELECT} WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            return False
        job = job_to_dict(row)
        if job["status"] != "done" or job["category_status"] != "pending":
            return False
        platform, kind, group = job["platform"], job["kind"], job["group"]
        if not (platform and kind and group):
            self._finish_category(
                job_id, status="failed", error="category selection is incomplete"
            )
            return True
        items = self._result_items(job["files"])
        if len(items) != 1:
            error = (
                "no downloaded files to categorize"
                if not items
                else "multiple downloaded items; categorize manually in Inbound"
            )
            self._finish_category(job_id, status="failed", error=error)
            return True
        try:
            result = await categorize_item(
                self.settings,
                self.client,
                items[0],
                platform,
                kind,
                group,
                job["target_device"] or "",
            )
        except asyncio.CancelledError:
            raise
        except InboundError as exc:
            log.warning("job %s categorization failed: %s", job_id, exc)
            self._finish_category(job_id, status="failed", error=str(exc))
        except Exception as exc:  # noqa: BLE001
            log.exception("job %s categorization crashed", job_id)
            self._finish_category(
                job_id, status="failed", error=f"internal error: {exc}"
            )
        else:
            log.info("job %s categorized to %s", job_id, result["path"])
            self._finish_category(job_id, status="done", path=result["path"])
            guide_url = result.get("guide_url") or ""
            if guide_url:
                await guides.fetch_and_store_quiet(
                    self.settings.archive_root, result["path"], guide_url
                )
        return True

    async def process_pending_category(self) -> bool:
        """Categorize one finished download awaiting automatic categorization."""
        with session_scope() as conn:
            row = conn.execute(
                f"{_JOB_SELECT} WHERE status = 'done' AND category_status = 'pending' "
                "ORDER BY id LIMIT 1"
            ).fetchone()
        if row is None:
            return False
        return await self._categorize_job(row["id"])

    def _persist(self, job_id: int, progress: JobProgress) -> None:
        now = utc_iso()
        files_json = json.dumps(list(progress.files)) if progress.status == "done" else "[]"
        with session_scope() as conn:
            if progress.status in TERMINAL_STATUSES:
                conn.execute(
                    "UPDATE jobs SET status = ?, gid = COALESCE(?, gid), total_bytes = ?, "
                    "completed_bytes = ?, error = ?, files = ?, finished_at = ?, "
                    "started_at = COALESCE(started_at, ?), category_status = CASE WHEN ? IN "
                    "('failed', 'cancelled') THEN NULL ELSE category_status END WHERE id = ?",
                    (
                        progress.status,
                        progress.gid,
                        progress.total_bytes,
                        progress.completed_bytes,
                        progress.error,
                        files_json,
                        now,
                        now,
                        progress.status,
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
                categorized = await self.process_pending_category()
                processed = await self.process_one()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("download worker iteration failed")
                categorized = processed = False
            if categorized or processed:
                continue
            try:
                await asyncio.wait_for(self._wakeup.wait(), timeout=WAKEUP_TIMEOUT)
            except TimeoutError:
                pass
