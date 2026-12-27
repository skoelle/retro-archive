# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""REST API endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .inbound import InboundConflict, InboundValidationError
from .inbox import InboxRequest
from .jobqueue import JobQueue

router = APIRouter(prefix="/api")


@router.post("/inbox", status_code=202)
async def post_inbox(payload: InboxRequest, request: Request) -> JSONResponse:
    """Queue a download link; duplicate active URLs return 409 with the job id."""
    queue: JobQueue = request.app.state.queue
    try:
        job, created = queue.enqueue(
            payload.url,
            payload.title,
            payload.note,
            force=payload.force,
            platform=payload.platform,
            kind=payload.kind,
            group=payload.group,
            guide_url=payload.guide_url,
            target_device=payload.target_device,
            urls=payload.urls,
            location=payload.location,
        )
    except InboundConflict as exc:
        return JSONResponse(status_code=409, content={"detail": str(exc)})
    except InboundValidationError as exc:
        return JSONResponse(status_code=422, content={"detail": str(exc)})
    if not created:
        return JSONResponse(
            status_code=409,
            content={"detail": "duplicate url", "job_id": job["id"]},
        )
    return JSONResponse(status_code=202, content=job)
