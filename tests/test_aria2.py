# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from app.aria2 import (
    PROGRESS_STATUS_KEYS,
    Aria2Client,
    Aria2Error,
    Aria2Status,
    Aria2TransportError,
    build_request,
    download_options,
    parse_response,
    parse_status,
    torrent_url_kind,
)
from tests.fixtures.fake_aria2 import FakeAria2


def test_build_request_without_secret_keeps_params():
    params = [["https://example.org/file.zip"], {"dir": "/archive/_inbound"}]
    body = build_request("aria2.addUri", params, request_id=7)
    assert body == {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "aria2.addUri",
        "params": [["https://example.org/file.zip"], {"dir": "/archive/_inbound"}],
    }
    assert params[0] == ["https://example.org/file.zip"]


def test_build_request_prepends_token_without_mutating():
    params = ["gid-1"]
    body = build_request("aria2.tellStatus", params, secret="topsecret")
    assert body["params"] == ["token:topsecret", "gid-1"]
    assert params == ["gid-1"]


def test_download_options_use_aria2_strings(tmp_path):
    opts = download_options(tmp_path / "_inbound")
    assert opts == {
        "dir": str(tmp_path / "_inbound"),
        "allow-overwrite": "false",
        "auto-file-renaming": "true",
        "file-allocation": "none",
    }


def test_download_options_for_torrents_disable_seeding_and_metadata(tmp_path):
    opts = download_options(tmp_path / "_inbound", torrent=True)
    assert opts == {
        "dir": str(tmp_path / "_inbound"),
        "allow-overwrite": "false",
        "auto-file-renaming": "true",
        "file-allocation": "none",
        "seed-time": "0",
        "bt-save-metadata": "false",
    }
    http_torrent = download_options(
        tmp_path / "_inbound", torrent=True, follow_torrent=True
    )
    assert http_torrent["follow-torrent"] == "mem"
    assert http_torrent["seed-time"] == "0"
    verified = download_options(
        tmp_path / "_inbound", torrent=True, check_integrity=True
    )
    assert verified["check-integrity"] == "true"
    assert "check-integrity" not in opts


def test_torrent_url_kind_classifies_magnets_and_torrent_urls():
    assert torrent_url_kind("magnet:?xt=urn:btih:" + "a" * 40) == "magnet"
    assert torrent_url_kind("https://example.org/file.torrent") == "torrent"
    assert torrent_url_kind("ftp://example.org/FILE.TORRENT?x=1") == "torrent"
    assert torrent_url_kind("https://example.org/file.zip") is None
    assert torrent_url_kind("") is None


def test_add_uri_sets_torrent_options_only_for_magnet(fake_aria2: FakeAria2, tmp_path: Path):
    magnet = "magnet:?xt=urn:btih:" + "a" * 40
    torrent_url = "https://example.org/MAME.torrent"

    async def scenario():
        client = fake_aria2.client()
        try:
            await client.add_uri(magnet, tmp_path / "_inbound")
            await client.add_uri("https://example.org/file.zip", tmp_path / "_inbound")
            await client.add_uri(torrent_url, tmp_path / "_inbound")
            await client.add_uri(
                torrent_url, tmp_path / "_inbound", check_integrity=True
            )
            await client.add_uri(
                "https://example.org/file.zip",
                tmp_path / "_inbound",
                check_integrity=True,
            )
        finally:
            await client.aclose()

    asyncio.run(scenario())
    add_calls = [call for call in fake_aria2.calls if call["method"] == "aria2.addUri"]
    magnet_opts = add_calls[0]["params"][1]
    http_opts = add_calls[1]["params"][1]
    torrent_opts = add_calls[2]["params"][1]
    verified_torrent_opts = add_calls[3]["params"][1]
    verified_http_opts = add_calls[4]["params"][1]
    assert add_calls[0]["params"][0] == [magnet]
    assert add_calls[2]["params"][0] == [torrent_url]
    assert magnet_opts["seed-time"] == "0"
    assert magnet_opts["bt-save-metadata"] == "false"
    assert "follow-torrent" not in magnet_opts
    assert "check-integrity" not in magnet_opts
    assert "seed-time" not in http_opts and "bt-save-metadata" not in http_opts
    assert "follow-torrent" not in http_opts
    assert "check-integrity" not in http_opts
    assert torrent_opts["seed-time"] == "0"
    assert torrent_opts["bt-save-metadata"] == "false"
    assert torrent_opts["follow-torrent"] == "mem"
    assert "check-integrity" not in torrent_opts
    assert verified_torrent_opts["check-integrity"] == "true"
    assert verified_torrent_opts["follow-torrent"] == "mem"
    assert "check-integrity" not in verified_http_opts


def test_parse_response():
    assert parse_response({"result": "gid-1"}) == "gid-1"
    with pytest.raises(Aria2Error, match="aria2 error 1: boom"):
        parse_response({"error": {"code": 1, "message": "boom"}})
    with pytest.raises(Aria2Error, match="aria2 error: weird"):
        parse_response({"error": "weird"})
    with pytest.raises(Aria2Error, match="no result"):
        parse_response({})
    with pytest.raises(Aria2Error, match="malformed"):
        parse_response([])


def test_parse_status_with_files_and_ints():
    st = parse_status(
        {
            "gid": "gid-1",
            "status": "active",
            "totalLength": "100",
            "completedLength": "40",
            "downloadSpeed": "25",
            "dir": "/archive/_inbound",
            "files": [{"path": "/archive/_inbound/a.zip"}, {"path": ""}],
        }
    )
    assert st == Aria2Status(
        gid="gid-1",
        status="active",
        total_bytes=100,
        completed_bytes=40,
        download_speed=25,
        directory="/archive/_inbound",
        files=("/archive/_inbound/a.zip",),
    )


def test_parse_status_tolerates_missing_fields():
    st = parse_status({"gid": "gid-1", "status": "waiting"})
    assert st.total_bytes == 0 and st.completed_bytes == 0 and st.files == ()
    with pytest.raises(Aria2Error, match="invalid status"):
        parse_status({"gid": "gid-1"})
    followed = parse_status(
        {"gid": "gid-1", "status": "complete", "followedBy": ["gid-2"]}
    )
    assert followed.followed_by == ("gid-2",)


def test_add_uri_and_tell_status_with_fake(fake_aria2: FakeAria2, tmp_path: Path):
    async def scenario():
        client = fake_aria2.client(secret="token-value")
        try:
            gid = await client.add_uri("https://example.org/file.zip", tmp_path / "_inbound")
            status = await client.tell_status(gid)
            return gid, status
        finally:
            await client.aclose()

    gid, status = asyncio.run(scenario())
    assert gid == "gid-1"
    assert status.gid == gid and status.status == "active"
    assert status.total_bytes == 100 and status.completed_bytes == 0
    assert status.files == (f"{tmp_path / '_inbound'}/download.zip",)
    add_call, status_call = fake_aria2.calls
    assert add_call["method"] == "aria2.addUri"
    assert add_call["params"][0] == "token:token-value"
    assert add_call["params"][1] == ["https://example.org/file.zip"]
    assert add_call["params"][2] == download_options(tmp_path / "_inbound")
    assert status_call["params"] == ["token:token-value", gid]


def test_tell_status_follows_scripted_transitions(fake_aria2: FakeAria2, tmp_path: Path):
    async def scenario():
        client = fake_aria2.client()
        try:
            gid = await client.add_uri("https://example.org/file.zip", tmp_path)
            cur = fake_aria2.statuses[gid]
            fake_aria2.script(
                gid,
                {**cur, "completedLength": "40"},
                {**cur, "status": "complete", "completedLength": "100"},
            )
            first = await client.tell_status(gid)
            second = await client.tell_status(gid)
            return first, second
        finally:
            await client.aclose()

    first, second = asyncio.run(scenario())
    assert first.status == "active" and first.completed_bytes == 40
    assert second.status == "complete" and second.completed_bytes == 100


def test_tell_status_with_keys_and_force_remove(fake_aria2: FakeAria2, tmp_path: Path):
    async def scenario():
        client = fake_aria2.client()
        try:
            gid = await client.add_uri("https://example.org/file.zip", tmp_path)
            lean = await client.tell_status(gid, keys=PROGRESS_STATUS_KEYS)
            removed = await client.force_remove(gid)
            return gid, lean, removed
        finally:
            await client.aclose()

    gid, lean, removed = asyncio.run(scenario())
    assert gid == "gid-1" and removed == gid
    assert lean.total_bytes == 100 and lean.files == ()
    tell_call = next(c for c in fake_aria2.calls if c["method"] == "aria2.tellStatus")
    assert tell_call["params"] == [gid, list(PROGRESS_STATUS_KEYS)]
    remove_call = next(c for c in fake_aria2.calls if c["method"] == "aria2.forceRemove")
    assert remove_call["params"] == [gid]
    async def missing():
        client = fake_aria2.client()
        try:
            await client.tell_status(gid)
        finally:
            await client.aclose()

    with pytest.raises(Aria2Error, match="not found"):
        asyncio.run(missing())


def test_active_and_waiting_gids(fake_aria2: FakeAria2, tmp_path: Path):
    async def scenario():
        client = fake_aria2.client()
        try:
            active_gid = await client.add_uri("https://example.org/active.zip", tmp_path)
            fake_aria2.statuses["gid-wait"] = {
                "gid": "gid-wait",
                "status": "waiting",
                "totalLength": "0",
                "completedLength": "0",
            }
            fake_aria2.statuses["gid-done"] = {
                "gid": "gid-done",
                "status": "complete",
                "totalLength": "1",
                "completedLength": "1",
            }
            return (
                active_gid,
                await client.active_gids(),
                await client.waiting_gids(),
            )
        finally:
            await client.aclose()

    active_gid, active, waiting = asyncio.run(scenario())
    assert active == (active_gid,)
    assert waiting == ("gid-wait",)


def test_transport_timeout_detail_is_preserved(fake_aria2: FakeAria2):
    fake_aria2.transport_error = httpx.ReadTimeout("")

    async def scenario():
        client = fake_aria2.client()
        try:
            await client.tell_status("gid-1")
        finally:
            await client.aclose()

    with pytest.raises(Aria2TransportError, match="aria2 request failed: ReadTimeout"):
        asyncio.run(scenario())


def test_rpc_error_raises(fake_aria2: FakeAria2):
    fake_aria2.method_errors["aria2.addUri"] = {"code": 1, "message": "download failed"}

    async def scenario():
        client = fake_aria2.client()
        try:
            await client.add_uri("https://example.org/file.zip", "/tmp")
        finally:
            await client.aclose()

    with pytest.raises(Aria2Error, match="download failed"):
        asyncio.run(scenario())


def test_rpc_error_with_http_400_is_not_transport_error(fake_aria2: FakeAria2):
    fake_aria2.method_error_status = 400
    fake_aria2.method_errors["aria2.forceRemove"] = {
        "code": 1,
        "message": "GID gid-gone is not found",
    }

    async def scenario():
        client = fake_aria2.client()
        try:
            await client.force_remove("gid-gone")
        finally:
            await client.aclose()

    with pytest.raises(Aria2Error, match="GID gid-gone is not found") as excinfo:
        asyncio.run(scenario())
    assert not isinstance(excinfo.value, Aria2TransportError)


def test_http_error_without_json_rpc_error_is_transport_error():
    transport = httpx.MockTransport(
        lambda request: httpx.Response(400, text="bad request")
    )

    async def scenario():
        client = Aria2Client("http://aria2.test/jsonrpc", transport=transport)
        try:
            await client.tell_status("gid-1")
        finally:
            await client.aclose()

    with pytest.raises(Aria2TransportError, match="HTTP 400"):
        asyncio.run(scenario())


def test_unknown_gid_raises(fake_aria2: FakeAria2):
    async def scenario():
        client = fake_aria2.client()
        try:
            await client.tell_status("missing")
        finally:
            await client.aclose()

    with pytest.raises(Aria2Error, match="not found"):
        asyncio.run(scenario())


def test_http_and_transport_errors_raise(fake_aria2: FakeAria2):
    async def scenario():
        fake_aria2.http_status = 502
        client = fake_aria2.client()
        try:
            await client.tell_status("gid-1")
        finally:
            await client.aclose()

    with pytest.raises(Aria2Error, match="request failed"):
        asyncio.run(scenario())

    async def scenario_connect():
        fake_aria2.http_status = None
        fake_aria2.transport_error = httpx.ConnectError("connection refused")
        client = fake_aria2.client()
        try:
            await client.tell_status("gid-1")
        finally:
            await client.aclose()

    with pytest.raises(Aria2Error, match="request failed"):
        asyncio.run(scenario_connect())


def test_invalid_json_raises():
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="not json"))

    async def scenario():
        client = Aria2Client("http://aria2.test/jsonrpc", transport=transport)
        try:
            await client.tell_status("gid-1")
        finally:
            await client.aclose()

    with pytest.raises(Aria2Error, match="invalid JSON"):
        asyncio.run(scenario())
