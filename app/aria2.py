# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""aria2 JSON-RPC client and pure helper functions."""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

DEFAULT_TIMEOUT = 120.0
PROGRESS_STATUS_KEYS = (
    "gid",
    "status",
    "totalLength",
    "completedLength",
    "downloadSpeed",
    "dir",
    "errorCode",
    "errorMessage",
    "followedBy",
)


def torrent_url_kind(url: str) -> str | None:
    """Classify a magnet URI or direct .torrent URL, or return None for other URLs."""
    if not isinstance(url, str) or not url:
        return None
    if url.lower().startswith("magnet:"):
        return "magnet"
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme.lower() in {"http", "https", "ftp"} and parts.path.lower().endswith(
        ".torrent"
    ):
        return "torrent"
    return None


class Aria2Error(RuntimeError):
    """aria2 transport, protocol or JSON-RPC error."""


class Aria2TransportError(Aria2Error):
    """aria2 could not be reached or returned an unusable HTTP/JSON response."""


@dataclass(frozen=True)
class Aria2Status:
    gid: str
    status: str
    total_bytes: int = 0
    completed_bytes: int = 0
    download_speed: int = 0
    directory: str = ""
    files: tuple[str, ...] = ()
    error_code: str = ""
    error_message: str = ""
    followed_by: tuple[str, ...] = ()


def build_request(
    method: str, params: list[Any], secret: str = "", request_id: int = 1
) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 request, prepending the aria2 token when configured."""
    rpc_params = list(params)
    if secret:
        rpc_params.insert(0, f"token:{secret}")
    return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": rpc_params}


def download_options(
    directory: Path | str,
    *,
    torrent: bool = False,
    follow_torrent: bool = False,
    check_integrity: bool = False,
) -> dict[str, str]:
    """aria2 options that never overwrite an existing file and avoid preallocation."""
    options = {
        "dir": str(directory),
        "allow-overwrite": "false",
        "auto-file-renaming": "true",
        "file-allocation": "none",
    }
    if torrent:
        options.update({"seed-time": "0", "bt-save-metadata": "false"})
    if follow_torrent:
        options["follow-torrent"] = "mem"
    if check_integrity:
        options["check-integrity"] = "true"
    return options


def parse_response(payload: Any) -> Any:
    """Return the JSON-RPC result or raise Aria2Error."""
    if not isinstance(payload, dict):
        raise Aria2Error("aria2 returned a malformed response")
    error = payload.get("error")
    if error is not None:
        if isinstance(error, dict):
            code = error.get("code", "unknown")
            message = error.get("message", "unknown error")
            raise Aria2Error(f"aria2 error {code}: {message}")
        raise Aria2Error(f"aria2 error: {error}")
    if "result" not in payload:
        raise Aria2Error("aria2 response has no result")
    return payload["result"]


def _to_int(value: Any) -> int:
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return 0


def parse_status(result: Any) -> Aria2Status:
    """Convert a tellStatus result into an Aria2Status."""
    if not isinstance(result, dict) or not result.get("gid") or not result.get("status"):
        raise Aria2Error("aria2 returned an invalid status")
    files: list[str] = []
    for item in result.get("files") or []:
        if isinstance(item, dict) and item.get("path"):
            files.append(str(item["path"]))
    followed = [
        str(item)
        for item in result.get("followedBy") or []
        if isinstance(item, str) and item
    ]
    return Aria2Status(
        gid=str(result["gid"]),
        status=str(result["status"]),
        total_bytes=_to_int(result.get("totalLength")),
        completed_bytes=_to_int(result.get("completedLength")),
        download_speed=_to_int(result.get("downloadSpeed")),
        directory=str(result.get("dir") or ""),
        files=tuple(files),
        error_code=str(result.get("errorCode") or ""),
        error_message=str(result.get("errorMessage") or ""),
        followed_by=tuple(followed),
    )


class Aria2Client:
    """Async JSON-RPC client for aria2."""

    def __init__(
        self,
        rpc_url: str,
        secret: str = "",
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.rpc_url = rpc_url
        self.secret = secret
        self._ids = itertools.count(1)
        self._client = httpx.AsyncClient(transport=transport, timeout=timeout)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _call(
        self, method: str, params: list[Any], *, timeout: float | None = None
    ) -> Any:
        body = build_request(method, params, self.secret, next(self._ids))
        try:
            if timeout is None:
                response = await self._client.post(self.rpc_url, json=body)
            else:
                response = await self._client.post(self.rpc_url, json=body, timeout=timeout)
        except httpx.HTTPError as exc:
            detail = str(exc) or type(exc).__name__
            raise Aria2TransportError(f"aria2 request failed: {detail}") from exc
        try:
            payload = response.json()
        except ValueError as exc:
            detail = str(exc) or type(exc).__name__
            if response.is_error:
                raise Aria2TransportError(
                    f"aria2 request failed: HTTP {response.status_code} invalid JSON: {detail}"
                ) from exc
            raise Aria2TransportError(f"aria2 returned invalid JSON: {detail}") from exc
        if response.is_error:
            if isinstance(payload, dict) and payload.get("error") is not None:
                return parse_response(payload)
            raise Aria2TransportError(
                f"aria2 request failed: HTTP {response.status_code}"
            )
        return parse_response(payload)

    async def add_uri(
        self, url: str, directory: Path | str, *, check_integrity: bool = False
    ) -> str:
        """Queue one URI in aria2 and return its GID."""
        kind = torrent_url_kind(url)
        result = await self._call(
            "aria2.addUri",
            [
                [url],
                download_options(
                    directory,
                    torrent=kind is not None,
                    follow_torrent=kind == "torrent",
                    check_integrity=check_integrity and kind is not None,
                ),
            ],
        )
        if not isinstance(result, str) or not result:
            raise Aria2Error("aria2 returned no GID")
        return result

    async def tell_status(
        self,
        gid: str,
        *,
        keys: tuple[str, ...] | None = None,
        timeout: float | None = None,
    ) -> Aria2Status:
        """Fetch the current status for a GID, optionally limited to selected keys."""
        params: list[Any] = [gid]
        if keys is not None:
            params.append(list(keys))
        result = await self._call("aria2.tellStatus", params, timeout=timeout)
        return parse_status(result)

    async def force_remove(self, gid: str) -> str:
        """Force aria2 to stop an active download and remove its control state."""
        result = await self._call("aria2.forceRemove", [gid])
        if not isinstance(result, str) or not result:
            raise Aria2Error("aria2 returned no GID")
        return result

    @staticmethod
    def _parse_gids(result: Any) -> tuple[str, ...]:
        if not isinstance(result, list):
            raise Aria2Error("aria2 returned an invalid GID list")
        gids: list[str] = []
        for item in result:
            if isinstance(item, dict) and isinstance(item.get("gid"), str) and item["gid"]:
                gids.append(item["gid"])
        return tuple(gids)

    async def active_gids(self, *, timeout: float | None = None) -> tuple[str, ...]:
        """Return GIDs of downloads currently active in aria2."""
        return self._parse_gids(
            await self._call("aria2.tellActive", [["gid"]], timeout=timeout)
        )

    async def waiting_gids(self, *, timeout: float | None = None) -> tuple[str, ...]:
        """Return up to 1000 queued/waiting aria2 GIDs."""
        return self._parse_gids(
            await self._call("aria2.tellWaiting", [0, 1000, ["gid"]], timeout=timeout)
        )
