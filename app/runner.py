# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Executes one queued download job via aria2. No database access here."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

from .aria2 import (
    PROGRESS_STATUS_KEYS,
    Aria2Client,
    Aria2Error,
    Aria2Status,
    Aria2TransportError,
)
from .paths import relative_inbound_path

log = logging.getLogger(__name__)
POLL_INTERVAL = 1.0
TRANSPORT_RETRY_TIMEOUT = 300.0
TRANSPORT_RETRY_INTERVAL = 10.0
TERMINAL_STATUSES = frozenset({"done", "failed", "cancelled"})

_STATUS_MAP = {
    "waiting": "running",
    "active": "running",
    "paused": "running",
    "complete": "done",
    "error": "failed",
    "removed": "cancelled",
}


@dataclass(frozen=True)
class JobProgress:
    status: str
    gid: str | None = None
    total_bytes: int = 0
    completed_bytes: int = 0
    download_speed: int = 0
    error: str | None = None
    files: tuple[str, ...] = ()
    transport_error: bool = False


def _from_status(status: Aria2Status, inbound_dir: Path) -> JobProgress:
    mapped = _STATUS_MAP.get(status.status, "failed")
    error: str | None = None
    if mapped == "failed":
        if status.status not in _STATUS_MAP:
            error = f"unknown aria2 status: {status.status}"
        elif status.error_code or status.error_message:
            error = f"aria2 error {status.error_code or 'unknown'}: {status.error_message or 'failed'}"
        else:
            error = "aria2 reported an error"
    elif mapped == "cancelled":
        error = "removed from aria2"
    files: list[str] = []
    if mapped == "done":
        for raw in status.files:
            try:
                rel = relative_inbound_path(inbound_dir, status.directory, raw)
            except ValueError:
                log.warning("ignoring aria2 file outside inbound directory: %s", raw)
                continue
            if rel not in files:
                files.append(rel)
    return JobProgress(
        status=mapped,
        gid=status.gid,
        total_bytes=status.total_bytes,
        completed_bytes=status.completed_bytes,
        download_speed=status.download_speed,
        error=error,
        files=tuple(files),
    )


async def _read_status(client: Aria2Client, gid: str) -> Aria2Status:
    """Read progress fields only; fetch the full file list once complete."""
    status = await client.tell_status(gid, keys=PROGRESS_STATUS_KEYS)
    if status.followed_by:
        return status
    if status.status == "complete":
        return await client.tell_status(gid)
    return status


async def _read_status_with_retry(
    client: Aria2Client,
    gid: str,
    retry_timeout: float,
    retry_interval: float,
) -> Aria2Status:
    """Retry transient aria2 transport failures until the retry timeout expires."""
    loop = asyncio.get_running_loop()
    failed_at: float | None = None
    while True:
        try:
            return await _read_status(client, gid)
        except Aria2TransportError as exc:
            now = loop.time()
            if failed_at is None:
                failed_at = now
            elapsed = now - failed_at
            if elapsed >= max(retry_timeout, 0.0):
                raise
            delay = min(max(retry_interval, 0.0), max(retry_timeout, 0.0) - elapsed)
            log.warning(
                "aria2 status transport error for %s: %s; retrying in %.1fs",
                gid,
                exc,
                delay,
            )
            await asyncio.sleep(delay)


def _followed_gid(status: Aria2Status) -> str | None:
    if not status.followed_by:
        return None
    if len(status.followed_by) != 1:
        raise Aria2Error(
            f"aria2 followed {len(status.followed_by)} downloads; only one is supported"
        )
    return status.followed_by[0]


async def _poll(
    client: Aria2Client,
    gid: str,
    interval: float,
    inbound_dir: Path,
    retry_timeout: float,
    retry_interval: float,
) -> AsyncIterator[JobProgress]:
    while True:
        await asyncio.sleep(interval)
        try:
            status = await _read_status_with_retry(
                client, gid, retry_timeout, retry_interval
            )
        except Aria2Error as exc:
            yield JobProgress(
                status="failed", gid=gid, error=str(exc), transport_error=True
            )
            return
        try:
            followed = _followed_gid(status)
        except Aria2Error as exc:
            yield JobProgress(status="failed", gid=gid, error=str(exc))
            return
        if followed is not None:
            gid = followed
            yield JobProgress(
                status="running",
                gid=gid,
                total_bytes=status.total_bytes,
                completed_bytes=status.completed_bytes,
                download_speed=status.download_speed,
            )
            continue
        progress = _from_status(status, inbound_dir)
        yield progress
        if progress.status in TERMINAL_STATUSES:
            return


async def run_job(
    client: Aria2Client,
    url: str,
    inbound_dir: Path,
    gid: str | None = None,
    interval: float = POLL_INTERVAL,
    directory: Path | None = None,
    transport_retry_timeout: float = TRANSPORT_RETRY_TIMEOUT,
    transport_retry_interval: float = TRANSPORT_RETRY_INTERVAL,
) -> AsyncIterator[JobProgress]:
    """Yield progress updates for one job until it reaches a terminal status."""
    target_dir = directory or inbound_dir
    verify_existing = False
    if gid is not None:
        try:
            status = await _read_status_with_retry(
                client, gid, transport_retry_timeout, transport_retry_interval
            )
        except Aria2TransportError as exc:
            yield JobProgress(
                status="failed", gid=gid, error=str(exc), transport_error=True
            )
            return
        except Aria2Error:
            gid = None
            verify_existing = True
        else:
            try:
                followed = _followed_gid(status)
            except Aria2Error as exc:
                yield JobProgress(status="failed", gid=gid, error=str(exc))
                return
            if followed is not None:
                gid = followed
                yield JobProgress(
                    status="running",
                    gid=gid,
                    total_bytes=status.total_bytes,
                    completed_bytes=status.completed_bytes,
                    download_speed=status.download_speed,
                )
            else:
                progress = _from_status(status, inbound_dir)
                if progress.status in ("failed", "cancelled"):
                    gid = None
                    verify_existing = True
                else:
                    yield progress
                    if progress.status in TERMINAL_STATUSES:
                        return
    if gid is None:
        try:
            gid = await client.add_uri(
                url, target_dir, check_integrity=verify_existing
            )
        except Aria2Error as exc:
            yield JobProgress(
                status="failed",
                error=str(exc),
                transport_error=isinstance(exc, Aria2TransportError),
            )
            return
        yield JobProgress(status="running", gid=gid)
    async for progress in _poll(
        client,
        gid,
        interval,
        inbound_dir,
        transport_retry_timeout,
        transport_retry_interval,
    ):
        yield progress
