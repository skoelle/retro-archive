# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""DB-backed job queue with a single download worker."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import time
from collections.abc import Callable
from typing import Any

from . import guides
from .aria2 import Aria2Client, Aria2Error, Aria2TransportError
from .config import Settings, ensure_inbound_dir
from .db import is_locked_error, session_scope, utc_iso
from .inbound import (
    InboundConflict,
    InboundError,
    InboundValidationError,
    categorize_item,
    normalize_category,
    normalize_target_device,
)
from .locations import LOCAL, LocationError, require_location, root_for
from .models import (
    ACTIVE_JOB_STATUSES,
    DUPLICATE_JOB_STATUSES,
    JOB_COLUMNS,
    decode_job_items,
    job_to_dict,
)
from .paths import validate_segment
from .runner import (
    POLL_INTERVAL,
    TERMINAL_STATUSES,
    TRANSPORT_RETRY_INTERVAL,
    TRANSPORT_RETRY_TIMEOUT,
    run_job,
)

log = logging.getLogger(__name__)
WAKEUP_TIMEOUT = 2.0
DB_LOCK_RETRY_DELAY = 0.5
DB_LOCK_RETRY_MAX_DELAY = 5.0
DB_LOCK_RETRY_TIMEOUT = 60.0
_JOB_SELECT = f"SELECT {', '.join(JOB_COLUMNS)} FROM jobs"


def _retry_db_locked(operation: Callable[[], Any], description: str) -> Any:
    """Retry a DB operation on transient SQLite lock errors."""
    deadline = time.monotonic() + DB_LOCK_RETRY_TIMEOUT
    delay = DB_LOCK_RETRY_DELAY
    while True:
        try:
            return operation()
        except sqlite3.OperationalError as exc:
            if not is_locked_error(exc) or time.monotonic() >= deadline:
                raise
            log.warning(
                "database locked while %s; retrying in %.2fs", description, delay
            )
            time.sleep(delay)
            delay = min(delay * 2, DB_LOCK_RETRY_MAX_DELAY)


class JobNotFound(RuntimeError):
    """The requested job does not exist."""


class JobNotRetryable(RuntimeError):
    """The job is not in a retryable failed or cancelled state."""


class JobQueue:
    def __init__(
        self,
        settings: Settings,
        client: Aria2Client,
        poll_interval: float | None = None,
        transport_retry_timeout: float | None = None,
        transport_retry_interval: float | None = None,
    ) -> None:
        self.settings = settings
        self.client = client
        self.poll_interval = POLL_INTERVAL if poll_interval is None else poll_interval
        self.transport_retry_timeout = (
            TRANSPORT_RETRY_TIMEOUT
            if transport_retry_timeout is None
            else transport_retry_timeout
        )
        self.transport_retry_interval = (
            TRANSPORT_RETRY_INTERVAL
            if transport_retry_interval is None
            else transport_retry_interval
        )
        self._wakeup = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pending_removals: set[str] = set()
        self._cancel_requested: set[int] = set()
        self._startup_cleanup_done = False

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
        urls: list[str] | None = None,
        platform: str | None = None,
        kind: str | None = None,
        group: str | None = None,
        guide_url: str = "",
        target_device: str = "",
        location: str = LOCAL,
    ) -> tuple[dict[str, Any], bool]:
        """Add a job, or return the existing duplicate unless force allows a finished URL."""
        category = normalize_category(platform, kind, group)
        clean_device = normalize_target_device(target_device)
        try:
            clean_location = require_location(self.settings, location)
        except LocationError as exc:
            raise InboundValidationError(str(exc)) from exc
        if category is None and (clean_device or clean_location != LOCAL):
            raise InboundValidationError(
                "location and target_device require platform, kind and group"
            )
        if category and category[2] == "12_Device_Installations" and not clean_device:
            raise InboundValidationError("target_device is required for device installations")
        url_list = list(urls) if urls is not None else ([url] if url else [])
        if not url_list or any(not isinstance(item, str) or not item.strip() for item in url_list):
            raise InboundValidationError("url is required")
        url_list = [item.strip() for item in url_list]
        if len(set(url_list)) != len(url_list):
            raise InboundValidationError("duplicate url in request")
        if len(url_list) > 1:
            if not title.strip():
                raise InboundValidationError("title is required for multiple urls")
            try:
                title = validate_segment(title, "title", max_length=150)
            except ValueError as exc:
                raise InboundValidationError(
                    f"title must be a safe folder name for multiple urls: {exc}"
                ) from exc
            ensure_inbound_dir(self.settings)
            if os.path.lexists(self.settings.inbound_dir / title):
                raise InboundConflict(f"inbound folder already exists: {title}")
        url = url_list[0]
        items = [
            {
                "url": item,
                "gid": None,
                "status": "queued",
                "total_bytes": 0,
                "completed_bytes": 0,
                "download_speed": 0,
                "error": None,
                "files": [],
            }
            for item in url_list
        ]
        category_group = category[2] if category else None
        category_platform = category[0] if category else None
        category_kind = category[1] if category else None
        category_device = clean_device if category else None
        category_status = "pending" if category else None
        ensure_inbound_dir(self.settings)
        created = False
        with session_scope() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = self._find_duplicate(conn, url_list, force)
            if row is None:
                try:
                    cur = conn.execute(
                        "INSERT INTO jobs (url, title, note, guide_url, status, created_at, "
                        "items, category_group, category_platform, category_kind, "
                        "category_target_device, category_location, category_status) "
                        "VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            url,
                            title,
                            note,
                            guide_url,
                            utc_iso(),
                            json.dumps(items),
                            category_group,
                            category_platform,
                            category_kind,
                            category_device,
                            clean_location,
                            category_status,
                        ),
                    )
                except sqlite3.IntegrityError:
                    row = self._find_duplicate(conn, url_list, force)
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
        conn: sqlite3.Connection, urls: list[str], force: bool
    ) -> sqlite3.Row | None:
        statuses = ACTIVE_JOB_STATUSES if force else DUPLICATE_JOB_STATUSES
        placeholders = ", ".join("?" for _ in statuses)
        rows = conn.execute(
            f"{_JOB_SELECT} WHERE status IN ({placeholders}) ORDER BY id",
            statuses,
        ).fetchall()
        wanted = set(urls)
        for row in rows:
            existing = {item["url"] for item in decode_job_items(row)}
            if wanted & existing:
                return row
        return None

    @staticmethod
    def _find_active_duplicate(
        conn: sqlite3.Connection, urls: list[str], exclude_id: int
    ) -> sqlite3.Row | None:
        placeholders = ", ".join("?" for _ in ACTIVE_JOB_STATUSES)
        rows = conn.execute(
            f"{_JOB_SELECT} WHERE status IN ({placeholders}) AND id != ? ORDER BY id",
            (*ACTIVE_JOB_STATUSES, exclude_id),
        ).fetchall()
        wanted = set(urls)
        for row in rows:
            existing = {item["url"] for item in decode_job_items(row)}
            if wanted & existing:
                return row
        return None

    def list_jobs(
        self,
        limit: int = 50,
        *,
        include_hidden: bool = False,
        only_hidden: bool = False,
    ) -> list[dict[str, Any]]:
        if only_hidden:
            where_sql = " WHERE hidden_at IS NOT NULL"
        elif include_hidden:
            where_sql = ""
        else:
            where_sql = " WHERE hidden_at IS NULL"
        with session_scope() as conn:
            rows = conn.execute(
                f"{_JOB_SELECT}{where_sql} ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [job_to_dict(row) for row in rows]

    def queued_positions(self) -> dict[int, int]:
        """Return 1-based queue positions for queued jobs in worker order."""
        try:
            with session_scope() as conn:
                rows = conn.execute(
                    "SELECT id FROM jobs WHERE status = 'queued' ORDER BY id"
                ).fetchall()
        except sqlite3.Error as exc:
            log.warning("could not list queued positions: %s", exc)
            return {}
        return {int(row["id"]): index for index, row in enumerate(rows, start=1)}

    def hide(self, job_id: int) -> bool:
        """Hide one finished, non-pending job from the default job list."""
        with session_scope() as conn:
            cur = conn.execute(
                "UPDATE jobs SET hidden_at = ? WHERE id = ? AND status = 'done' "
                "AND hidden_at IS NULL AND (category_status IS NULL OR category_status != 'pending')",
                (utc_iso(), job_id),
            )
            hidden = cur.rowcount > 0
        if hidden:
            log.info("hidden job %s", job_id)
        return hidden

    def hide_finished(self) -> int:
        """Hide all visible finished jobs whose categorization is not pending."""
        with session_scope() as conn:
            cur = conn.execute(
                "UPDATE jobs SET hidden_at = ? WHERE status = 'done' AND hidden_at IS NULL "
                "AND (category_status IS NULL OR category_status != 'pending')",
                (utc_iso(),),
            )
            count = cur.rowcount
        if count:
            log.info("hidden %d finished job(s)", count)
        return int(count)

    def unhide(self, job_id: int) -> bool:
        """Restore one hidden finished job to the visible job list."""
        with session_scope() as conn:
            cur = conn.execute(
                "UPDATE jobs SET hidden_at = NULL WHERE id = ? AND status = 'done' "
                "AND hidden_at IS NOT NULL",
                (job_id,),
            )
            restored = cur.rowcount > 0
        if restored:
            log.info("restored job %s", job_id)
        return restored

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

    def retry(self, job_id: int) -> dict[str, Any]:
        """Resume a failed or cancelled job in place, keeping its GID and progress."""

        def operation() -> dict[str, Any]:
            with session_scope() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(f"{_JOB_SELECT} WHERE id = ?", (job_id,)).fetchone()
                if row is None:
                    raise JobNotFound("Job not found.")
                job = job_to_dict(row)
                if job["status"] not in ("failed", "cancelled"):
                    raise JobNotRetryable("Only failed or cancelled jobs can be retried.")
                urls = list(job.get("urls") or [])
                if not urls and job.get("url"):
                    urls = [job["url"]]
                if not urls or any(
                    not isinstance(url, str) or not url.strip() for url in urls
                ):
                    raise InboundValidationError("url is required")
                duplicate = self._find_active_duplicate(conn, urls, job_id)
                if duplicate is not None:
                    raise InboundConflict(
                        f"URL is already active as job #{duplicate['id']}."
                    )
                items = [dict(item) for item in job.get("items") or []]
                if not items:
                    items = [
                        {
                            "url": url,
                            "gid": None,
                            "status": "queued",
                            "total_bytes": 0,
                            "completed_bytes": 0,
                            "download_speed": 0,
                            "error": None,
                            "files": [],
                        }
                        for url in urls
                    ]
                for item in items:
                    if item["status"] == "done":
                        continue
                    item["status"] = "queued"
                    item["error"] = None
                    item["download_speed"] = 0
                total = sum(int(item["total_bytes"]) for item in items)
                completed = sum(int(item["completed_bytes"]) for item in items)
                category = normalize_category(
                    job.get("platform"), job.get("kind"), job.get("group")
                )
                category_status = "pending" if category is not None else None
                cur = conn.execute(
                    "UPDATE jobs SET status = 'queued', error = NULL, started_at = NULL, "
                    "finished_at = NULL, items = ?, total_bytes = ?, completed_bytes = ?, "
                    "category_status = ?, category_path = NULL, category_error = NULL "
                    "WHERE id = ? AND status IN ('failed', 'cancelled')",
                    (
                        json.dumps(items),
                        total,
                        completed,
                        category_status,
                        job_id,
                    ),
                )
                if cur.rowcount == 0:
                    raise JobNotRetryable("Only failed or cancelled jobs can be retried.")
                updated = conn.execute(
                    f"{_JOB_SELECT} WHERE id = ?", (job_id,)
                ).fetchone()
                if updated is None:
                    raise JobNotFound("Job not found.")
                return job_to_dict(updated)

        retried = _retry_db_locked(operation, f"retrying job {job_id}")
        self.notify()
        log.info("resumed job %s in place", job_id)
        return retried

    @staticmethod
    def _mark_cancelled_items(items: list[dict[str, Any]]) -> None:
        for item in items:
            if item["status"] not in TERMINAL_STATUSES:
                item["status"] = "cancelled"
                item["error"] = "cancelled by user"
                item["download_speed"] = 0

    async def cancel(self, job_id: int) -> str:
        """Cancel a queued or running job without deleting partial files."""
        with session_scope() as conn:
            row = conn.execute(f"{_JOB_SELECT} WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            return "not_found"
        status = str(row["status"])
        if status == "queued":
            items = decode_job_items(row)
            self._mark_cancelled_items(items)
            with session_scope() as conn:
                cur = conn.execute(
                    "UPDATE jobs SET status = 'cancelled', error = ?, finished_at = ?, "
                    "items = ?, category_status = NULL WHERE id = ? AND status = 'queued'",
                    ("cancelled by user", utc_iso(), json.dumps(items), job_id),
                )
                cancelled = cur.rowcount > 0
            if cancelled:
                log.info("cancelled queued job %s", job_id)
                self._cancel_requested.discard(job_id)
                return "cancelled"
            with session_scope() as conn:
                row = conn.execute(f"{_JOB_SELECT} WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return "not_found"
            status = str(row["status"])
        if status != "running":
            return "conflict"
        items = decode_job_items(row)
        gids = {str(value) for value in (row["gid"],) if value}
        gids.update(str(item["gid"]) for item in items if item["gid"])
        self._cancel_requested.add(job_id)
        try:
            for gid in sorted(gids):
                try:
                    await self.client.force_remove(gid)
                except Aria2TransportError:
                    raise
                except Aria2Error as exc:
                    log.info(
                        "aria2 did not remove %s while cancelling job %s: %s",
                        gid,
                        job_id,
                        exc,
                    )
        except Aria2TransportError as exc:
            self._cancel_requested.discard(job_id)
            log.warning("could not contact aria2 to cancel job %s: %s", job_id, exc)
            return "aria2_error"
        self._mark_cancelled_items(items)
        with session_scope() as conn:
            cur = conn.execute(
                "UPDATE jobs SET status = 'cancelled', error = ?, finished_at = ?, "
                "items = ?, category_status = NULL WHERE id = ? AND status = 'running'",
                ("cancelled by user", utc_iso(), json.dumps(items), job_id),
            )
            updated = cur.rowcount > 0
        if not updated:
            self._cancel_requested.discard(job_id)
            with session_scope() as conn:
                row = conn.execute(
                    f"{_JOB_SELECT} WHERE id = ?", (job_id,)
                ).fetchone()
            return "not_found" if row is None else "conflict"
        log.info("cancelled running job %s", job_id)
        self.notify()
        return "cancelled"

    def _claim_next(self) -> dict[str, Any] | None:
        def claim() -> dict[str, Any] | None:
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
                claimed = conn.execute(
                    f"{_JOB_SELECT} WHERE id = ?", (row["id"],)
                ).fetchone()
            return job_to_dict(claimed) if claimed is not None else None

        return _retry_db_locked(claim, "claiming next job")

    async def process_one(self) -> bool:
        """Run the next queued job, if any. Returns True when a job was processed."""
        job = self._claim_next()
        if job is None:
            return False
        job_id = job["id"]
        log.info("started job %s", job_id)
        items = self._load_items(job_id)
        if job_id in self._cancel_requested:
            self._mark_cancelled_items(items)
            await self._save_items(
                job_id,
                items,
                status="cancelled",
                error="cancelled by user",
                gid=job["gid"],
                final=True,
            )
            self._cancel_requested.discard(job_id)
            await self._categorize_job(job_id)
            return True
        multi = len(items) > 1
        download_dir = self.settings.inbound_dir
        if multi:
            ensure_inbound_dir(self.settings)
            download_dir = self.settings.inbound_dir / job["title"]
            try:
                if download_dir.is_symlink():
                    raise OSError("inbound staging path is a symlink")
                download_dir.mkdir(exist_ok=True)
                if not download_dir.is_dir():
                    raise OSError("inbound staging path is not a directory")
            except OSError as exc:
                message = f"could not create inbound folder: {exc}"
                for item in items:
                    if item["status"] not in TERMINAL_STATUSES:
                        item["status"] = "failed"
                        item["error"] = message
                await self._save_items(
                    job_id,
                    items,
                    status="failed",
                    error=message,
                    gid=job["gid"],
                    final=True,
                )
                await self._categorize_job(job_id)
                return True
        current_gid = job["gid"]
        cancelled = False
        try:
            for item in items:
                if item["status"] in TERMINAL_STATUSES:
                    continue
                if job_id in self._cancel_requested:
                    cleanup_gid = item["gid"] or current_gid
                    if cleanup_gid:
                        await self._cleanup_gid(cleanup_gid)
                    self._mark_cancelled_items(items)
                    cancelled = True
                    break
                transport_failure = False
                async for progress in run_job(
                    self.client,
                    item["url"],
                    self.settings.inbound_dir,
                    gid=item["gid"],
                    interval=self.poll_interval,
                    directory=download_dir,
                    transport_retry_timeout=self.transport_retry_timeout,
                    transport_retry_interval=self.transport_retry_interval,
                ):
                    if job_id in self._cancel_requested:
                        cleanup_gid = item["gid"] or progress.gid or current_gid
                        if cleanup_gid:
                            await self._cleanup_gid(cleanup_gid)
                        self._mark_cancelled_items(items)
                        cancelled = True
                        break
                    if progress.gid:
                        item["gid"] = progress.gid
                        current_gid = progress.gid
                    item["status"] = (
                        progress.status if progress.status in TERMINAL_STATUSES else "running"
                    )
                    item["total_bytes"] = progress.total_bytes
                    item["completed_bytes"] = progress.completed_bytes
                    item["download_speed"] = (
                        0
                        if progress.status in TERMINAL_STATUSES
                        else progress.download_speed
                    )
                    item["error"] = (
                        progress.error
                        if progress.status in ("failed", "cancelled")
                        else None
                    )
                    if progress.status == "done":
                        item["files"] = list(progress.files)
                    if progress.transport_error:
                        transport_failure = True
                        cleanup_gid = item["gid"] or progress.gid
                        if cleanup_gid:
                            await self._cleanup_gid(cleanup_gid)
                        for other in items:
                            if other is item or other["status"] in TERMINAL_STATUSES:
                                continue
                            other["status"] = "cancelled"
                            other["error"] = "not started after aria2 transport error"
                        break
                    final_status, _files, final_error = self._item_result(items)
                    if final_status is not None:
                        await self._save_items(
                            job_id,
                            items,
                            status=final_status,
                            error=final_error,
                            gid=current_gid,
                            final=True,
                        )
                    else:
                        await self._save_items(
                            job_id,
                            items,
                            status="running",
                            error=None,
                            gid=current_gid,
                            final=False,
                        )
                if cancelled or transport_failure:
                    break
            if cancelled:
                final_status, final_error = "cancelled", "cancelled by user"
            else:
                final_status, _files, final_error = self._item_result(items)
                if final_status is None:
                    final_status, final_error = "failed", "download did not complete"
            await self._save_items(
                job_id,
                items,
                status=final_status,
                error=final_error,
                gid=current_gid,
                final=True,
            )
            if cancelled:
                self._cancel_requested.discard(job_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.exception("job %s crashed", job_id)
            message = f"internal error: {exc}"
            for item in items:
                if item["status"] not in TERMINAL_STATUSES:
                    item["status"] = "failed"
                    item["error"] = message
            await self._save_items(
                job_id,
                items,
                status="failed",
                error=message,
                gid=job["gid"],
                final=True,
            )
        await self._categorize_job(job_id)
        return True

    async def _cleanup_gid(self, gid: str) -> bool:
        try:
            await self.client.force_remove(gid)
        except Aria2TransportError as exc:
            log.warning("aria2 cleanup failed for %s: %s", gid, exc)
            self._pending_removals.add(gid)
            return False
        except Aria2Error as exc:
            log.warning("aria2 did not remove %s: %s", gid, exc)
        return True

    async def _flush_pending_removals(self) -> bool:
        if not self._pending_removals:
            return True
        for gid in list(self._pending_removals):
            if await self._cleanup_gid(gid):
                self._pending_removals.discard(gid)
        return not self._pending_removals

    def _tracked_gids(self) -> set[str]:
        tracked: set[str] = set()
        with session_scope() as conn:
            rows = conn.execute(
                f"{_JOB_SELECT} WHERE status IN ('queued', 'running')"
            ).fetchall()
        for row in rows:
            if row["gid"]:
                tracked.add(str(row["gid"]))
            for item in decode_job_items(row):
                if item["gid"]:
                    tracked.add(item["gid"])
        return tracked

    async def _cleanup_untracked_downloads(self) -> bool:
        """Remove active/waiting aria2 GIDs that do not belong to any queued/running job."""
        try:
            active = await self.client.active_gids()
            waiting = await self.client.waiting_gids()
        except Aria2Error as exc:
            log.warning("could not inspect aria2 downloads: %s", exc)
            return False
        tracked = self._tracked_gids()
        for gid in list(tracked):
            try:
                status = await self.client.tell_status(
                    gid, keys=("gid", "status", "followedBy")
                )
            except Aria2Error:
                continue
            tracked.update(status.followed_by)
        for gid in sorted((set(active) | set(waiting)) - tracked):
            log.info("removing untracked aria2 download %s", gid)
            await self._cleanup_gid(gid)
        return True

    def _load_items(self, job_id: int) -> list[dict[str, Any]]:
        def load() -> list[dict[str, Any]]:
            with session_scope() as conn:
                row = conn.execute(
                    "SELECT items, url, gid, status, total_bytes, completed_bytes, error, files "
                    "FROM jobs WHERE id = ?",
                    (job_id,),
                ).fetchone()
            return decode_job_items(row) if row is not None else []

        return _retry_db_locked(load, f"loading items for job {job_id}")

    @staticmethod
    def _item_result(
        items: list[dict[str, Any]],
    ) -> tuple[str | None, list[str], str | None]:
        if any(item["status"] not in TERMINAL_STATUSES for item in items):
            return None, [], None
        files: list[str] = []
        failed_errors: list[str] = []
        cancelled_errors: list[str] = []
        for item in items:
            if item["status"] == "done":
                for relative in item["files"]:
                    if relative not in files:
                        files.append(relative)
                continue
            if item["status"] == "failed":
                message = item["error"] or "download failed"
                if len(items) > 1:
                    message = f"{item['url']}: {message}"
                failed_errors.append(message)
            else:
                message = item["error"] or "removed from aria2"
                if len(items) > 1:
                    message = f"{item['url']}: {message}"
                cancelled_errors.append(message)
        errors = failed_errors or cancelled_errors
        if not errors:
            return "done", files, None
        status = "failed" if any(item["status"] == "failed" for item in items) else "cancelled"
        return status, [], "; ".join(errors)

    async def _retry_db_locked_async(
        self, description: str, operation: Callable[[], Any]
    ) -> Any:
        delay = DB_LOCK_RETRY_DELAY
        while True:
            try:
                return operation()
            except sqlite3.OperationalError as exc:
                if not is_locked_error(exc):
                    raise
                log.warning(
                    "database locked while %s; retrying in %.2fs", description, delay
                )
                await asyncio.sleep(delay)
                delay = min(delay * 2, DB_LOCK_RETRY_MAX_DELAY)

    async def _save_items(
        self,
        job_id: int,
        items: list[dict[str, Any]],
        *,
        status: str,
        error: str | None,
        gid: str | None,
        final: bool,
    ) -> None:
        now = utc_iso()
        total = sum(int(item["total_bytes"]) for item in items)
        completed = sum(int(item["completed_bytes"]) for item in items)
        files: list[str] = []
        if final and status == "done":
            for item in items:
                for relative in item["files"]:
                    if relative not in files:
                        files.append(relative)
        if final:
            for item in items:
                item["download_speed"] = 0
        items_json = json.dumps(items)

        def write() -> None:
            with session_scope() as conn:
                if final:
                    conn.execute(
                        "UPDATE jobs SET status = ?, gid = COALESCE(?, gid), total_bytes = ?, "
                        "completed_bytes = ?, error = ?, files = ?, items = ?, finished_at = ?, "
                        "started_at = COALESCE(started_at, ?), category_status = CASE WHEN ? IN "
                        "('failed', 'cancelled') THEN NULL ELSE category_status END WHERE id = ?",
                        (
                            status,
                            gid,
                            total,
                            completed,
                            error,
                            json.dumps(files),
                            items_json,
                            now,
                            now,
                            status,
                            job_id,
                        ),
                    )
                else:
                    conn.execute(
                        "UPDATE jobs SET status = 'running', gid = COALESCE(?, gid), "
                        "total_bytes = ?, completed_bytes = ?, error = NULL, items = ?, "
                        "started_at = COALESCE(started_at, ?) WHERE id = ?",
                        (gid, total, completed, items_json, now, job_id),
                    )

        await self._retry_db_locked_async(f"saving job {job_id}", write)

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
        def update() -> None:
            with session_scope() as conn:
                conn.execute(
                    "UPDATE jobs SET category_status = ?, category_path = ?, category_error = ? "
                    "WHERE id = ? AND category_status = 'pending'",
                    (status, path, error, job_id),
                )

        _retry_db_locked(update, f"finishing category for job {job_id}")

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
        location = job.get("category_location") or LOCAL
        try:
            result = await categorize_item(
                self.settings,
                self.client,
                items[0],
                platform,
                kind,
                group,
                job["target_device"] or "",
                location=location,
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
                target_root = root_for(
                    self.settings, result.get("location") or location
                )
                await guides.fetch_and_store_quiet(
                    target_root,
                    result["path"],
                    guide_url,
                    location=result.get("location") or location,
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

    async def _worker(self) -> None:
        while True:
            self._wakeup.clear()
            try:
                if not self._startup_cleanup_done:
                    if not await self._cleanup_untracked_downloads():
                        await asyncio.sleep(min(WAKEUP_TIMEOUT, 1.0))
                        continue
                    self._startup_cleanup_done = True
                if not await self._flush_pending_removals():
                    await asyncio.sleep(min(WAKEUP_TIMEOUT, 1.0))
                    continue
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
