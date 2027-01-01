# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""In-memory aria2 JSON-RPC fake for tests (no sockets, no network)."""
from __future__ import annotations

import json
from typing import Any

import httpx

from app.aria2 import Aria2Client


class FakeAria2:
    """Minimal aria2 RPC state machine served through httpx.MockTransport."""

    def __init__(self, file_name: str = "download.zip") -> None:
        self.file_name = file_name
        self.file_names: list[str] = []
        self.calls: list[dict[str, Any]] = []
        self.statuses: dict[str, dict[str, Any]] = {}
        self.steps: dict[str, list[dict[str, Any]]] = {}
        self.method_errors: dict[str, dict[str, Any]] = {}
        self.method_error_status = 200
        self.method_transport_errors: dict[str, Exception] = {}
        self.method_transport_failures: dict[str, list[Exception]] = {}
        self.http_status: int | None = None
        self.transport_error: Exception | None = None
        self._next_id = 1

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def client(self, secret: str = "") -> Aria2Client:
        return Aria2Client("http://aria2.test/jsonrpc", secret, transport=self.transport())

    def script(self, gid: str, *statuses: dict[str, Any]) -> None:
        self.steps[gid] = [dict(item) for item in statuses]

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if self.transport_error is not None:
            raise self.transport_error
        if self.http_status is not None:
            return httpx.Response(self.http_status, text="error")
        try:
            body = json.loads(request.content)
        except ValueError:
            return httpx.Response(400, json={"error": {"code": -32700, "message": "parse error"}})
        self.calls.append(body)
        method = body.get("method")
        if isinstance(method, str) and method in self.method_transport_errors:
            raise self.method_transport_errors[method]
        failures = self.method_transport_failures.get(method)
        if failures:
            raise failures.pop(0)
        if method in self.method_errors:
            error = self.method_errors[method]
            return httpx.Response(
                self.method_error_status,
                json={"jsonrpc": "2.0", "id": body.get("id"), "error": error},
            )
        params = list(body.get("params") or [])
        if params and isinstance(params[0], str) and params[0].startswith("token:"):
            params = params[1:]
        if method == "aria2.addUri":
            result = self._add_uri(params)
        elif method == "aria2.tellStatus":
            result = self._tell_status(params)
        elif method == "aria2.forceRemove":
            result = self._force_remove(params)
        elif method == "aria2.tellActive":
            result = self._list_statuses(params[:1], ("active",))
        elif method == "aria2.tellWaiting":
            result = self._list_statuses(params[:3], ("waiting", "paused"))
        else:
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": body.get("id"),
                    "error": {"code": -32601, "message": f"method {method} not found"},
                },
            )
        if isinstance(result, tuple):
            code, message = result
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": body.get("id"),
                    "error": {"code": code, "message": message},
                },
            )
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body.get("id"), "result": result})

    def _add_uri(self, params: list[Any]) -> str:
        if len(params) != 2 or not isinstance(params[0], list) or not isinstance(params[1], dict):
            return (-32602, "Invalid parameters")
        options = params[1]
        gid = f"gid-{self._next_id}"
        self._next_id += 1
        directory = str(options.get("dir", ""))
        file_name = self.file_names.pop(0) if self.file_names else self.file_name
        path = f"{directory}/{file_name}" if directory else file_name
        self.statuses[gid] = {
            "gid": gid,
            "status": "active",
            "totalLength": "100",
            "completedLength": "0",
            "dir": directory,
            "files": [{"path": path}],
        }
        return gid

    def _tell_status(self, params: list[Any]) -> Any:
        if len(params) not in (1, 2) or not isinstance(params[0], str):
            return (-32602, "Invalid parameters")
        keys: list[str] | None = None
        if len(params) == 2:
            if not isinstance(params[1], list) or not all(
                isinstance(key, str) for key in params[1]
            ):
                return (-32602, "Invalid parameters")
            keys = params[1]
        gid = params[0]
        if gid in self.steps and self.steps[gid]:
            self.statuses[gid] = self.steps[gid].pop(0)
        if gid not in self.statuses:
            return (1, f"GID {gid} is not found")
        status = self.statuses[gid]
        if keys is not None:
            return {key: status[key] for key in keys if key in status}
        return status

    def _force_remove(self, params: list[Any]) -> Any:
        if len(params) != 1 or not isinstance(params[0], str):
            return (-32602, "Invalid parameters")
        gid = params[0]
        if gid not in self.statuses:
            return (1, f"GID {gid} is not found")
        self.statuses.pop(gid, None)
        self.steps.pop(gid, None)
        return gid

    def _list_statuses(self, params: list[Any], states: tuple[str, ...]) -> Any:
        keys: list[str] | None = None
        if len(params) == 1 and isinstance(params[0], list):
            keys = params[0]
        elif len(params) == 3 and isinstance(params[2], list):
            keys = params[2]
        elif params:
            return (-32602, "Invalid parameters")
        result = []
        for status in self.statuses.values():
            if str(status.get("status") or "") not in states:
                continue
            if keys is not None:
                result.append({key: status[key] for key in keys if key in status})
            else:
                result.append(status)
        return result
