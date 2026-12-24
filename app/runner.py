# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Executes one queued download job via aria2. No database access here."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

from .aria2 import Aria2Client, Aria2Error, Aria2Status

POLL_INTERVAL = 1.0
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
    error: str | None = None


def _from_status(status: Aria2Status) -> JobProgress:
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
    return JobProgress(
        status=mapped,
        gid=status.gid,
        total_bytes=status.total_bytes,
        completed_bytes=status.completed_bytes,
        error=error,
    )


async def _poll(
    client: Aria2Client, gid: str, interval: float
) -> AsyncIterator[JobProgress]:
    while True:
        await asyncio.sleep(interval)
        try:
            status = await client.tell_status(gid)
        except Aria2Error as exc:
            yield JobProgress(status="failed", gid=gid, error=str(exc))
            return
        progress = _from_status(status)
        yield progress
        if progress.status in TERMINAL_STATUSES:
            return


async def run_job(
    client: Aria2Client,
    url: str,
    inbound_dir: Path,
    gid: str | None = None,
    interval: float = POLL_INTERVAL,
) -> AsyncIterator[JobProgress]:
    """Yield progress updates for one job until it reaches a terminal status."""
    if gid is not None:
        try:
            status = await client.tell_status(gid)
        except Aria2Error:
            gid = None
        else:
            progress = _from_status(status)
            yield progress
            if progress.status in TERMINAL_STATUSES:
                return
    if gid is None:
        try:
            gid = await client.add_uri(url, inbound_dir)
        except Aria2Error as exc:
            yield JobProgress(status="failed", error=str(exc))
            return
        yield JobProgress(status="running", gid=gid)
    async for progress in _poll(client, gid, interval):
        yield progress
