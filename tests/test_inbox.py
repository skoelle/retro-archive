# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import create_app

URL = "https://example.org/file.zip"
MAGNET = (
    "magnet:?xt=urn:btih:1c6503237425928a78024956a8cd0060497bc5e9"
    "&dn=MAME%200.289%20ROMs%20%28split%29"
    "&tr=udp%3A%2F%2Ftracker.opentrackr.org%3A1337%2Fannounce"
)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/file.zip",
        "http://example.org/file.zip",
        "ftp://example.org/file.zip",
    ],
)
def test_inbox_accepts_allowed_schemes(client, url):
    r = client.post("/api/inbox", json={"url": url})
    assert r.status_code == 202
    body = r.json()
    assert body["url"] == url and body["status"] == "queued"
    assert body["title"] == "" and body["note"] == ""
    assert body["gid"] is None and body["created_at"].endswith("Z")
    assert body["files"] == []


def test_inbox_accepts_title_and_note_and_trims(client):
    r = client.post(
        "/api/inbox",
        json={"url": f"  {URL}  ", "title": "  My File  ", "note": "  details  "},
    )
    assert r.status_code == 202
    body = r.json()
    assert body["url"] == URL
    assert body["title"] == "My File"
    assert body["note"] == "details"


def test_inbox_accepts_optional_category(client):
    r = client.post(
        "/api/inbox",
        json={
            "url": URL,
            "platform": "  Amiga  ",
            "kind": "collection",
            "group": "01_Collections",
        },
    )
    assert r.status_code == 202
    body = r.json()
    assert body["platform"] == "Amiga"
    assert body["kind"] == "collection"
    assert body["group"] == "01_Collections"
    assert body["category_status"] == "pending"
    assert body["category_path"] is None and body["category_error"] is None


def test_inbox_accepts_media_category(client):
    r = client.post(
        "/api/inbox",
        json={
            "url": URL,
            "platform": "Music",
            "kind": "music",
            "group": "91_media",
        },
    )
    assert r.status_code == 202
    body = r.json()
    assert body["platform"] == "Music"
    assert body["kind"] == "music"
    assert body["group"] == "91_media"
    assert body["category_status"] == "pending"


@pytest.mark.parametrize(
    "category",
    [
        {"platform": "Amiga"},
        {"kind": "collection"},
        {"group": "01_Collections"},
        {"platform": "Amiga", "kind": "collection"},
        {"platform": "../escape", "kind": "collection", "group": "01_Collections"},
        {"platform": "GameCube/Wii", "kind": "collection", "group": "01_Collections"},
        {"platform": "Amiga", "kind": "bogus", "group": "01_Collections"},
        {"platform": "Amiga", "kind": "collection", "group": "99_Other"},
        {"platform": "x" * 151, "kind": "collection", "group": "01_Collections"},
    ],
)
def test_inbox_rejects_invalid_category(client, category):
    r = client.post("/api/inbox", json={"url": URL, **category})
    assert r.status_code == 422
    assert client.app.state.queue.list_jobs() == []


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"url": ""},
        {"url": "   "},
        {"url": "example.org/file.zip"},
        {"url": "file:///etc/passwd"},
        {"url": "javascript:alert(1)"},
        {"url": "gopher://example.org/x"},
        {"url": "http://"},
        {"url": "https://example.org/a b.zip"},
        {"url": "https://example.org/" + "a" * 2048},
        {"url": URL, "title": "x" * 201},
        {"url": URL, "note": "x" * 2001},
    ],
)
def test_inbox_rejects_invalid_payload(client, payload):
    assert client.post("/api/inbox", json=payload).status_code == 422


def test_inbox_duplicate_queued_and_done(client, cfg):
    first = client.post("/api/inbox", json={"url": URL, "title": "First"})
    assert first.status_code == 202
    job_id = first.json()["id"]

    dup = client.post("/api/inbox", json={"url": URL, "title": "Second"})
    assert dup.status_code == 409
    assert dup.json() == {"detail": "duplicate url", "job_id": job_id}

    with db.session_scope() as conn:
        conn.execute("UPDATE jobs SET status = 'done' WHERE id = ?", (job_id,))
    dup_done = client.post("/api/inbox", json={"url": URL})
    assert dup_done.status_code == 409
    assert dup_done.json()["job_id"] == job_id
    assert len(client.app.state.queue.list_jobs()) == 1


def test_inbox_allows_resubmit_after_failure(client):
    first = client.post("/api/inbox", json={"url": URL})
    job_id = first.json()["id"]
    with db.session_scope() as conn:
        conn.execute("UPDATE jobs SET status = 'failed' WHERE id = ?", (job_id,))
    second = client.post("/api/inbox", json={"url": URL})
    assert second.status_code == 202
    assert second.json()["id"] != job_id


def test_force_allows_redownload_of_done(client):
    first = client.post("/api/inbox", json={"url": URL})
    job_id = first.json()["id"]
    with db.session_scope() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'done', files = '[\"old.zip\"]' WHERE id = ?",
            (job_id,),
        )

    blocked = client.post("/api/inbox", json={"url": URL, "force": False})
    assert blocked.status_code == 409
    assert blocked.json()["job_id"] == job_id

    forced = client.post("/api/inbox", json={"url": URL, "force": True})
    assert forced.status_code == 202
    body = forced.json()
    assert body["id"] != job_id and body["status"] == "queued"
    assert body["files"] == []
    with db.session_scope() as conn:
        old = conn.execute("SELECT status, files FROM jobs WHERE id = ?", (job_id,)).fetchone()
    assert old["status"] == "done" and old["files"] == '["old.zip"]'
    assert len(client.app.state.queue.list_jobs()) == 2


@pytest.mark.parametrize("status", ["queued", "running"])
def test_force_does_not_duplicate_active_jobs(client, status):
    first = client.post("/api/inbox", json={"url": URL})
    job_id = first.json()["id"]
    with db.session_scope() as conn:
        conn.execute("UPDATE jobs SET status = ? WHERE id = ?", (status, job_id))
    forced = client.post("/api/inbox", json={"url": URL, "force": True})
    assert forced.status_code == 409
    assert forced.json() == {"detail": "duplicate url", "job_id": job_id}


def test_inbox_wakes_background_worker(cfg, fake_aria2, monkeypatch):
    monkeypatch.setattr("app.jobqueue.POLL_INTERVAL", 0.001)
    monkeypatch.setattr("app.jobqueue.WAKEUP_TIMEOUT", 0.01)
    fake_aria2.script(
        "gid-1",
        {
            "gid": "gid-1",
            "status": "complete",
            "totalLength": "100",
            "completedLength": "100",
            "dir": str(cfg.inbound_dir),
            "files": [{"path": str(cfg.inbound_dir / "file.zip")}],
        },
    )
    app = create_app(cfg, start_background=True, aria2=fake_aria2.client())
    with TestClient(app) as c:
        r = c.post("/api/inbox", json={"url": URL})
        assert r.status_code == 202
        for _ in range(300):
            jobs = app.state.queue.list_jobs()
            if jobs and jobs[0]["status"] == "done":
                break
            time.sleep(0.01)
    jobs = app.state.queue.list_jobs()
    assert jobs[0]["status"] == "done"


def test_inbox_response_has_job_fields(client):
    r = client.post("/api/inbox", json={"url": URL})
    assert set(r.json()) == {
        "id",
        "url",
        "urls",
        "title",
        "note",
        "guide_url",
        "status",
        "gid",
        "total_bytes",
        "completed_bytes",
        "error",
        "created_at",
        "started_at",
        "finished_at",
        "files",
        "platform",
        "kind",
        "group",
        "target_device",
        "category_location",
        "category_status",
        "category_path",
        "category_error",
        "items",
        "hidden_at",
    }
    body = r.json()
    assert body["hidden_at"] is None
    assert body["items"][0]["url"] == URL
    assert body["items"][0]["status"] == "queued"


def test_inbox_accepts_optional_target_device_with_category(client):
    r = client.post(
        "/api/inbox",
        json={
            "url": URL,
            "platform": "Amiga",
            "kind": "device_image",
            "group": "11_Device_Images",
            "target_device": "  Pi400  ",
        },
    )
    assert r.status_code == 202
    body = r.json()
    assert body["platform"] == "Amiga"
    assert body["kind"] == "device_image"
    assert body["group"] == "11_Device_Images"
    assert body["target_device"] == "Pi400"
    assert body["category_status"] == "pending"

    plain = client.post("/api/inbox", json={"url": "https://example.org/plain.zip"})
    assert plain.status_code == 202
    assert plain.json()["target_device"] is None


def test_inbox_device_installations_require_target_device(client):
    missing = client.post(
        "/api/inbox",
        json={
            "url": URL,
            "platform": "Amiga",
            "kind": "device_installation",
            "group": "12_Device_Installations",
        },
    )
    assert missing.status_code == 422
    wrong_kind = client.post(
        "/api/inbox",
        json={
            "url": URL,
            "platform": "Amiga",
            "kind": "emulator",
            "group": "12_Device_Installations",
            "target_device": "macOS",
        },
    )
    assert wrong_kind.status_code == 422
    wrong_group = client.post(
        "/api/inbox",
        json={
            "url": URL,
            "platform": "Amiga",
            "kind": "device_installation",
            "group": "11_Device_Images",
            "target_device": "macOS",
        },
    )
    assert wrong_group.status_code == 422
    accepted = client.post(
        "/api/inbox",
        json={
            "url": URL,
            "platform": "Amiga",
            "kind": "device_installation",
            "group": "12_Device_Installations",
            "target_device": "macOS",
        },
    )
    assert accepted.status_code == 202
    body = accepted.json()
    assert body["kind"] == "device_installation"
    assert body["group"] == "12_Device_Installations"
    assert body["target_device"] == "macOS"


def test_inbox_accepts_multiline_urls_as_one_job(client):
    second = "https://example.org/second.zip"
    r = client.post(
        "/api/inbox",
        json={
            "url": f"  {URL}\r\n\n{second}\n",
            "title": "Multi Pack",
        },
    )
    assert r.status_code == 202
    body = r.json()
    assert body["url"] == URL
    assert body["urls"] == [URL, second]
    assert body["title"] == "Multi Pack" and body["status"] == "queued"
    jobs = client.app.state.queue.list_jobs()
    assert len(jobs) == 1 and jobs[0]["urls"] == [URL, second]


def test_inbox_accepts_urls_array(client):
    second = "https://example.org/second.zip"
    r = client.post(
        "/api/inbox",
        json={"urls": [URL, second], "title": "Array Pack"},
    )
    assert r.status_code == 202
    body = r.json()
    assert body["url"] == URL and body["urls"] == [URL, second]
    assert body["title"] == "Array Pack"


@pytest.mark.parametrize(
    "payload",
    [
        {"url": URL, "urls": [URL]},
        {"urls": []},
        {"urls": ["https://example.org/a.zip", ""]},
        {"urls": [URL, URL], "title": "Dup"},
        {"url": f"{URL}\nhttps://example.org/two.zip", "title": ""},
        {"url": f"{URL}\nhttps://example.org/two.zip", "title": "bad/name"},
        {"url": f"{URL}\nhttps://example.org/two.zip", "title": ".hidden"},
        {"url": f"{URL}\nnot-a-url", "title": "Multi"},
        {"url": f"{URL}\n{URL}", "title": "Multi"},
    ],
)
def test_inbox_rejects_invalid_multi_url_payloads(client, payload):
    assert client.post("/api/inbox", json=payload).status_code == 422
    assert client.app.state.queue.list_jobs() == []


def test_inbox_multi_url_duplicate_checks_every_url(client):
    second = "https://example.org/second.zip"
    first = client.post(
        "/api/inbox",
        json={"url": f"{URL}\n{second}", "title": "Multi Pack"},
    )
    assert first.status_code == 202
    job_id = first.json()["id"]

    dup = client.post(
        "/api/inbox",
        json={"url": "https://example.org/other.zip\n" + second, "title": "Other"},
    )
    assert dup.status_code == 409
    assert dup.json() == {"detail": "duplicate url", "job_id": job_id}
    with db.session_scope() as conn:
        conn.execute("UPDATE jobs SET status = 'done' WHERE id = ?", (job_id,))
    done_dup = client.post("/api/inbox", json={"url": second})
    assert done_dup.status_code == 409 and done_dup.json()["job_id"] == job_id
    forced = client.post(
        "/api/inbox",
        json={"url": f"{second}\nhttps://example.org/new.zip", "title": "Forced", "force": True},
    )
    assert forced.status_code == 202
    assert forced.json()["id"] != job_id


def test_inbox_multi_title_conflict_returns_409(client, cfg):
    cfg.inbound_dir.mkdir(parents=True, exist_ok=True)
    (cfg.inbound_dir / "Taken").mkdir()
    r = client.post(
        "/api/inbox",
        json={
            "url": f"{URL}\nhttps://example.org/second.zip",
            "title": "Taken",
        },
    )
    assert r.status_code == 409
    assert "inbound folder already exists" in r.json()["detail"]
    assert client.app.state.queue.list_jobs() == []


def test_inbox_accepts_magnet_as_single_url_job(client):
    r = client.post(
        "/api/inbox",
        json={
            "url": MAGNET,
            "title": "MAME 0.289 ROMs (split)",
            "platform": "Arcade",
            "kind": "roms",
            "group": "04_RomsDirs",
        },
    )
    assert r.status_code == 202
    body = r.json()
    assert body["url"] == MAGNET and body["urls"] == [MAGNET]
    assert body["title"] == "MAME 0.289 ROMs (split)"
    assert body["category_status"] == "pending"
    assert len(client.app.state.queue.list_jobs()) == 1


@pytest.mark.parametrize(
    "magnet",
    [
        "magnet:?dn=missing-hash",
        "magnet:?xt=urn:btih:xyz",
        "magnet:?xt=urn:btih:" + "a" * 39,
        "magnet:?xt=urn:btih:" + "z" * 40,
        "magnet:?xt=urn:btih:" + "a" * 40 + " extra",
        "magnet:?xt=urn:btih:" + "a" * 40 + "&tr=" + "x" * 8200,
        MAGNET + "\n" + "https://example.org/other.zip",
        MAGNET + "\n" + MAGNET,
    ],
)
def test_inbox_rejects_invalid_or_multi_magnet_payloads(client, magnet):
    assert client.post("/api/inbox", json={"url": magnet, "title": "Pack"}).status_code == 422
    assert client.post("/api/inbox", json={"urls": [magnet, URL], "title": "Pack"}).status_code == 422
    assert client.app.state.queue.list_jobs() == []


def test_inbox_accepts_torrent_url_as_single_url_job(client):
    torrent_url = "https://example.org/files/MAME%200.289.torrent?token=abc"
    r = client.post(
        "/api/inbox",
        json={
            "url": torrent_url,
            "title": "MAME Torrent URL",
            "platform": "Arcade",
            "kind": "roms",
            "group": "04_RomsDirs",
        },
    )
    assert r.status_code == 202
    body = r.json()
    assert body["url"] == torrent_url and body["urls"] == [torrent_url]
    assert body["title"] == "MAME Torrent URL"
    assert client.app.state.queue.list_jobs()[0]["urls"] == [torrent_url]


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/a.torrent\nhttps://example.org/b.zip",
        "https://example.org/a.torrent\nhttps://example.org/b.torrent",
    ],
)
def test_inbox_rejects_torrent_url_in_multi_url_jobs(client, url):
    r = client.post("/api/inbox", json={"url": url, "title": "Pack"})
    assert r.status_code == 422
    assert "torrent urls are only supported as single-url jobs" in r.text
    assert client.app.state.queue.list_jobs() == []


def test_inbox_rejects_torrent_url_in_urls_array_with_other_url(client):
    r = client.post(
        "/api/inbox",
        json={
            "urls": ["https://example.org/a.torrent", URL],
            "title": "Pack",
        },
    )
    assert r.status_code == 422
    assert client.app.state.queue.list_jobs() == []


def test_inbox_accepts_magnet_in_single_item_urls_array(client):
    r = client.post("/api/inbox", json={"urls": [MAGNET]})
    assert r.status_code == 202
    assert r.json()["urls"] == [MAGNET]


def test_inbox_multi_url_requires_safe_title(client):
    r = client.post(
        "/api/inbox",
        json={"url": f"{URL}\nhttps://example.org/second.zip"},
    )
    assert r.status_code == 422
    assert "title is required for multiple urls" in r.text
    bad = client.post(
        "/api/inbox",
        json={
            "url": f"{URL}\nhttps://example.org/second.zip",
            "title": "../escape",
        },
    )
    assert bad.status_code == 422
    assert "safe folder name" in bad.text
