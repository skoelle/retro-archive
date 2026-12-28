# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import search
from app.config import Settings
from app.main import create_app
from app.sidecar import read_meta


def _write_entry(root: Path, relative: str, meta: str, files: dict[str, bytes] | None = None) -> Path:
    folder = root / relative
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "meta.yaml").write_text(meta, encoding="utf-8")
    for name, content in (files or {}).items():
        (folder / name).write_bytes(content)
    return folder


@pytest.fixture
def overlay_client(tmp_path, clean_env, fake_aria2):
    local = tmp_path / "archive"
    cloud = tmp_path / "Dropbox" / "RetroArchive"
    local.mkdir()
    cloud.mkdir(parents=True)
    _write_entry(
        local,
        "01_Collections/Amiga/LocalVision",
        "schema: 1\ntitle: Local Vision\nkind: collection\nplatform: Amiga\n",
        {"disk.hdf": b"local"},
    )
    cloud_folder = _write_entry(
        cloud,
        "01_Collections/Amiga/CloudVision",
        "schema: 1\ntitle: Cloud Vision\nkind: collection\nplatform: Amiga\n",
        {"track.mp3": b"music"},
    )
    _write_entry(
        local,
        "02_Games/Dreamcast/Shared",
        "schema: 1\ntitle: Shared Local\nkind: game\nplatform: Dreamcast\n",
        {"local.txt": b"local"},
    )
    _write_entry(
        cloud,
        "02_Games/Dreamcast/Shared",
        "schema: 1\ntitle: Shared Cloud\nkind: game\nplatform: Dreamcast\n",
        {"cloud.txt": b"cloud"},
    )
    _write_entry(
        cloud,
        "11_Device_Images/MiSTer/CloudImage",
        "schema: 1\ntitle: Cloud Image\nkind: device_image\nplatform: MiSTer\n",
    )
    cfg = Settings(
        archive_root=local,
        cloud_root=cloud,
        config_dir=tmp_path / "config",
    )
    app = create_app(cfg, start_background=False, aria2=fake_aria2.client())
    with TestClient(app) as client:
        yield client, cfg, cloud_folder, fake_aria2


def test_archive_and_search_merge_locations_and_mark_conflicts(overlay_client):
    client, _cfg, _cloud_folder, _fake = overlay_client
    archive = client.get("/archive")
    assert archive.status_code == 200
    for title in ("Local Vision", "Cloud Vision", "Shared Local", "Shared Cloud"):
        assert title in archive.text
    assert '<span class="badge entry-location">Local</span>' in archive.text
    assert '<span class="badge entry-location">Cloud</span>' in archive.text
    assert archive.text.count(">Conflict</span>") >= 2
    assert 'name="location"' in archive.text
    assert '<option value="cloud"' in archive.text
    assert 'hx-post="/archive/move"' in archive.text
    assert 'name="origin" value="archive"' in archive.text
    assert "Local ⇄" in archive.text and "Cloud ⇄" in archive.text

    local_only = client.get("/archive?location=local")
    assert "Local Vision" in local_only.text
    assert "Cloud Vision" not in local_only.text
    assert "location=local" in local_only.text

    cloud_only = client.get("/archive?location=cloud")
    assert "Cloud Vision" in cloud_only.text
    assert "Local Vision" not in cloud_only.text
    assert "Shared Cloud" in cloud_only.text and "Shared Local" not in cloud_only.text

    search_page = client.get("/search?location=cloud")
    assert search_page.status_code == 200
    assert "Cloud Vision" in search_page.text
    assert "Local Vision" not in search_page.text
    assert '<span class="badge conflict-flag"' in search_page.text
    assert '<option value="cloud"' in search_page.text
    assert 'hx-post="/archive/move"' in search_page.text
    assert 'name="origin" value="search"' in search_page.text
    assert 'hx-target="#search-results"' in search_page.text


def test_cloud_entry_links_contents_media_and_move(overlay_client):
    client, cfg, cloud_folder, _fake = overlay_client
    path = "01_Collections/Amiga/CloudVision"
    page = client.get(
        f"/archive/entry?path={path}&location=cloud&file=track.mp3"
    )
    assert page.status_code == 200
    assert "Cloud Vision" in page.text
    assert "Location</dt>" in page.text and "<dd>Cloud" in page.text
    assert "location=cloud" in page.text
    assert "Cloud ⇄" in page.text
    assert "Move to Local?" in page.text
    assert 'name="origin" value="entry"' in page.text
    assert "/archive/file?path=" in page.text and "location=cloud" in page.text

    media = client.get(f"/archive/file?path={path}&location=cloud&file=track.mp3")
    assert media.status_code == 200
    assert media.content == b"music"
    download = client.get(
        f"/archive/download?path={path}&location=cloud&file=track.mp3"
    )
    assert download.status_code == 200
    assert download.content == b"music"

    conflict = client.get(
        "/archive/entry?path=02_Games/Dreamcast/Shared&location=local"
    )
    assert "Conflict" in conflict.text
    assert "exists in both Local and Cloud" in conflict.text

    response = client.post(
        "/archive/move",
        data={
            "path": path,
            "location": "cloud",
            "target_location": "local",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert "path=01_Collections%2FAmiga%2FCloudVision" in response.headers["location"]
    assert "location=local" in response.headers["location"]
    moved_folder = cfg.archive_root / path
    assert moved_folder.is_dir()
    assert not (cloud_folder / "track.mp3").exists()
    assert (moved_folder / "track.mp3").read_bytes() == b"music"
    assert search.search_entries("Cloud Vision", location="local")["total"] == 1
    assert search.search_entries("Cloud Vision", location="cloud")["total"] == 0
    after = client.get(response.headers["location"])
    assert "Entry moved to Local." in after.text


def test_archive_card_move_updates_partial_and_reports_conflict(overlay_client):
    client, cfg, _cloud_folder, _fake = overlay_client
    path = "01_Collections/Amiga/CloudVision"
    archive = client.get("/archive")
    assert 'name="target_location" value="local"' in archive.text
    response = client.post(
        "/archive/move",
        data={
            "path": path,
            "location": "cloud",
            "target_location": "local",
            "origin": "archive",
            "return_to": "/archive?location=cloud#archive-entries",
        },
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200
    assert "<html" not in response.text
    assert 'id="archive-panel"' in response.text
    assert "Cloud Vision" not in response.text
    assert (cfg.archive_root / path).is_dir()

    conflict_path = "02_Games/Dreamcast/Shared"
    conflict = client.post(
        "/archive/move",
        data={
            "path": conflict_path,
            "location": "local",
            "target_location": "cloud",
            "origin": "archive",
            "return_to": "/archive#archive-entries",
        },
        headers={"HX-Request": "true"},
    )
    assert conflict.status_code == 200
    assert "<html" not in conflict.text
    assert 'class="flash error"' in conflict.text
    assert "target already exists" in conflict.text
    assert (cfg.archive_root / conflict_path / "local.txt").read_bytes() == b"local"
    assert (cfg.cloud_root / conflict_path / "cloud.txt").read_bytes() == b"cloud"


def test_search_card_move_updates_partial(overlay_client):
    client, cfg, _cloud_folder, _fake = overlay_client
    path = "01_Collections/Amiga/CloudVision"
    response = client.post(
        "/archive/move",
        data={
            "path": path,
            "location": "cloud",
            "target_location": "local",
            "origin": "search",
            "return_to": "/search?q=Cloud&location=cloud",
        },
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200
    assert "<html" not in response.text
    assert "Cloud Vision" not in response.text
    assert "Shared <mark>Cloud</mark>" in response.text
    assert (cfg.archive_root / path).is_dir()


def test_edit_move_redirects_back_to_edit(overlay_client):
    client, cfg, _cloud_folder, _fake = overlay_client
    path = "01_Collections/Amiga/CloudVision"
    response = client.post(
        "/archive/move",
        data={
            "path": path,
            "location": "cloud",
            "target_location": "local",
            "origin": "edit",
            "return_to": "/search?q=Cloud",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == (
        "/archive/edit?path=01_Collections%2FAmiga%2FCloudVision"
        "&return_to=%2Fsearch%3Fq%3DCloud"
    )
    assert (cfg.archive_root / path).is_dir()
    moved_page = client.get(response.headers["location"])
    assert moved_page.status_code == 200
    assert "Local ⇄" in moved_page.text
    assert 'name="target_location" value="cloud"' in moved_page.text
    assert '<input type="hidden" name="return_to" value="/search?q=Cloud">' in moved_page.text

    conflict_path = "02_Games/Dreamcast/Shared"
    error = client.post(
        "/archive/move",
        data={
            "path": conflict_path,
            "location": "local",
            "target_location": "cloud",
            "origin": "edit",
        },
    )
    assert error.status_code == 400
    assert "<h1>Edit</h1>" in error.text
    assert "target already exists" in error.text
    assert (cfg.archive_root / conflict_path).is_dir()


def test_move_conflict_keeps_both_entries(overlay_client):
    client, cfg, _cloud_folder, _fake = overlay_client
    path = "02_Games/Dreamcast/Shared"
    response = client.post(
        "/archive/move",
        data={"path": path, "location": "local", "target_location": "cloud"},
    )
    assert response.status_code == 400
    assert "target already exists" in response.text
    assert (cfg.archive_root / path / "local.txt").read_bytes() == b"local"
    assert (cfg.cloud_root / path / "cloud.txt").read_bytes() == b"cloud"


def test_cloud_entry_guide_save_uses_cloud_root(overlay_client):
    client, cfg, _cloud_folder, _fake = overlay_client
    path = "01_Collections/Amiga/CloudVision"
    response = client.post(
        "/archive/guide",
        data={
            "path": path,
            "location": "cloud",
            "url": "https://guides.example/cloud",
            "text": "Cloud guide text",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert "location=cloud" in response.headers["location"]
    assert "#guide" in response.headers["location"]
    folder = cfg.cloud_root / path
    assert (folder / "GETTING_STARTED.txt").read_text(encoding="utf-8") == "Cloud guide text"
    meta = read_meta(folder)
    assert meta["getting_started"]["url"] == "https://guides.example/cloud"
    assert not (cfg.archive_root / path).exists()
    indexed = search.search_entries(location="cloud")["items"]
    item = next(item for item in indexed if item["path"] == path)
    assert item["has_guide"] is True and item["location"] == "cloud"
    assert search.search_entries("Cloud Vision")["total"] == 1


def test_forms_and_admin_offer_both_locations(overlay_client):
    client, cfg, _cloud_folder, _fake = overlay_client
    index = client.get("/")
    assert '<select name="location">' in index.text
    assert '<option value="local"' in index.text
    assert '<option value="cloud"' in index.text
    inbound_dir = cfg.archive_root / "_inbound"
    inbound_dir.mkdir(exist_ok=True)
    (inbound_dir / "incoming.zip").write_bytes(b"zip")
    inbound = client.get("/inbound")
    assert '<select name="location">' in inbound.text
    assert '<option value="cloud"' in inbound.text

    admin = client.get("/admin")
    assert str(cfg.archive_root) in admin.text
    assert str(cfg.cloud_root) in admin.text
    assert "Cloud archive root" in admin.text
    assert "Location conflicts" in admin.text
    assert "02_Games/Dreamcast/Shared" in admin.text

    preview = client.post("/admin/backfill-devices/preview")
    assert preview.status_code == 200
    assert 'name="location" value="cloud"' in preview.text
    assert "11_Device_Images/MiSTer/CloudImage" in preview.text
    applied = client.post(
        "/admin/backfill-devices/apply",
        data={
            "path": ["11_Device_Images/MiSTer/CloudImage"],
            "location": ["cloud"],
            "device": ["MiSTer"],
        },
    )
    assert applied.status_code == 200
    assert "Device assignments applied: 1 updated" in applied.text
    assert read_meta(cfg.cloud_root / "11_Device_Images/MiSTer/CloudImage")[
        "target_device"
    ] == "MiSTer"
    assert search.search_entries(location="cloud", device="MiSTer")["total"] == 1


def test_edit_cloud_entry_preserves_location(overlay_client):
    client, cfg, _cloud_folder, _fake = overlay_client
    path = "01_Collections/Amiga/CloudVision"
    edit = client.get(f"/archive/edit?path={path}&location=cloud")
    assert edit.status_code == 200
    assert 'name="location" value="cloud"' in edit.text
    assert "location=cloud" in edit.text
    assert "Cloud ⇄" in edit.text
    assert 'name="origin" value="edit"' in edit.text
    assert 'name="target_location" value="local"' in edit.text
    assert "Unsaved changes in this form will be lost." in edit.text
    response = client.post(
        "/archive/edit",
        data={
            "path": path,
            "location": "cloud",
            "title": "Cloud Vision Updated",
            "kind": "collection",
            "platform": "Amiga",
            "packaging": "folder",
            "target_device": "",
            "tags": "",
            "notes": "",
            "duplicate_of": "",
            "no_usb": "",
            "needs_extract": "",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert "location=cloud" in response.headers["location"]
    assert read_meta(cfg.cloud_root / path)["title"] == "Cloud Vision Updated"
    assert not (cfg.archive_root / path).exists()


def test_cloud_entry_usb_toggle_and_redirect_include_location(overlay_client):
    client, cfg, _cloud_folder, _fake = overlay_client
    path = "01_Collections/Amiga/CloudVision"
    response = client.post(
        "/archive/usb",
        data={
            "path": path,
            "location": "cloud",
            "no_usb": "true",
            "origin": "entry",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert "location=cloud" in response.headers["location"]
    assert read_meta(cfg.cloud_root / path)["no_usb"] is True
    assert not (cfg.archive_root / path).exists()
    assert "location=cloud" in response.headers["location"]
    assert "usb_saved=1" in response.headers["location"]
