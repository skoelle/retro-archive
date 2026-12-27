# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import guides, sidecar
from app.config import Settings
from app.main import create_app

PATH = "01_Collections/Amiga/AmigaVision"
GUIDE_URL = "https://guides.example/guides/getting-started/"
GUIDE_TEXT = "Step 1\n\nStep 2"


@pytest.fixture
def guide_client(sample_archive, tmp_path, clean_env, fake_aria2, monkeypatch):
    cfg = Settings(archive_root=sample_archive, config_dir=tmp_path / "guide-ui-config")
    app = create_app(cfg, start_background=False, aria2=fake_aria2.client())
    with TestClient(app) as client:
        yield client, cfg, monkeypatch


def _fake_fetch(monkeypatch, text=GUIDE_TEXT):
    async def fake_fetch(url, *, transport=None):
        fake_fetch.last_url = url
        return text

    monkeypatch.setattr(guides, "fetch_guide_text", fake_fetch)
    return fake_fetch


def test_archive_and_search_link_to_entry_detail(guide_client):
    client, _cfg, _monkeypatch = guide_client
    archive = client.get("/archive")
    assert archive.status_code == 200
    assert f'/archive/entry?path={PATH}' in archive.text
    assert "No guide" in archive.text
    search = client.get("/search?q=Amiga")
    assert f'/archive/entry?path={PATH}' in search.text
    assert '<span class="badge guide-missing">No guide</span>' in search.text


def test_entry_detail_shows_metadata_and_guide_form(guide_client):
    client, _cfg, _monkeypatch = guide_client
    page = client.get(f"/archive/entry?path={PATH}")
    assert page.status_code == 200
    assert "AmigaVision 2024" in page.text
    assert "Entry details" in page.text
    assert "Getting started" in page.text
    assert "No getting started text yet." in page.text
    assert 'action="/archive/guide/fetch"' in page.text
    assert 'name="guide_url"' not in page.text
    assert "Paste guide text manually" in page.text
    assert "Edit metadata" in page.text


def test_guide_fetch_previews_without_writing(guide_client):
    client, _cfg, monkeypatch = guide_client
    fake_fetch = _fake_fetch(monkeypatch)
    folder = client.app.state.settings.archive_root / PATH
    meta_before = (folder / "meta.yaml").read_bytes()
    response = client.post(
        "/archive/guide/fetch",
        data={"path": PATH, "url": f"  {GUIDE_URL}  "},
    )
    assert response.status_code == 200
    assert fake_fetch.last_url == GUIDE_URL
    assert "Review the extracted text" in response.text
    assert f'value="{GUIDE_URL}"' in response.text
    assert "Step 1\n\nStep 2" in response.text
    assert "Save guide" in response.text
    assert not (folder / "GETTING_STARTED.txt").exists()
    assert (folder / "meta.yaml").read_bytes() == meta_before


def test_guide_fetch_error_offers_manual_paste(guide_client):
    client, cfg, monkeypatch = guide_client

    async def fail_fetch(url, *, transport=None):
        raise guides.GuideFetchError("guide URL returned HTTP 503")

    monkeypatch.setattr(guides, "fetch_guide_text", fail_fetch)
    response = client.post(
        "/archive/guide/fetch", data={"path": PATH, "url": GUIDE_URL}
    )
    assert response.status_code == 502
    assert "guide URL returned HTTP 503" in response.text
    assert "Paste guide text manually" in response.text
    assert "<details class=\"guide-disclosure\" open>" in response.text
    assert not (cfg.archive_root / PATH / "GETTING_STARTED.txt").exists()


def test_guide_save_writes_text_and_redirects(guide_client):
    client, cfg, _monkeypatch = guide_client
    response = client.post(
        "/archive/guide",
        data={"path": PATH, "url": GUIDE_URL, "text": GUIDE_TEXT},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"].startswith(f"/archive/entry?path={PATH.replace('/', '%2F')}")
    assert response.headers["location"].endswith("#guide")
    folder = cfg.archive_root / PATH
    assert (folder / "GETTING_STARTED.txt").read_text(encoding="utf-8") == GUIDE_TEXT
    assert sidecar.read_meta(folder)["getting_started"]["url"] == GUIDE_URL

    page = client.get(response.headers["location"])
    assert page.status_code == 200
    assert "Getting started guide saved." in page.text
    assert "Step 1" in page.text and "Step 2" in page.text
    assert GUIDE_URL in page.text
    assert "Replace guide" in page.text
    archive = client.get("/archive")
    assert '<span class="badge guide-flag">Guide</span>' in archive.text
    assert '<span class="badge guide-missing">No guide</span>' in archive.text
    search = client.get("/search?q=Amiga")
    assert '<span class="badge guide-flag">Guide</span>' in search.text
    assert '<span class="badge guide-missing">No guide</span>' not in search.text


def test_entry_shows_guide_version_count(guide_client):
    client, _cfg, _monkeypatch = guide_client
    first = client.post(
        "/archive/guide",
        data={"path": PATH, "url": GUIDE_URL, "text": "First version"},
        follow_redirects=False,
    )
    page = client.get(first.headers["location"])
    assert 'class="muted guide-versions"' in page.text
    assert "1 guide version" in page.text
    second = client.post(
        "/archive/guide",
        data={"path": PATH, "url": GUIDE_URL, "text": "Second version"},
        follow_redirects=False,
    )
    page = client.get(second.headers["location"])
    assert "2 guide versions" in page.text


def test_guide_save_escapes_html(guide_client):
    client, cfg, _monkeypatch = guide_client
    payload = "<script>alert(1)</script>\nplain"
    response = client.post(
        "/archive/guide",
        data={"path": PATH, "url": GUIDE_URL, "text": payload},
    )
    assert response.status_code == 200
    assert "<script>alert(1)</script>" not in response.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in response.text
    assert (cfg.archive_root / PATH / "GETTING_STARTED.txt").read_text(
        encoding="utf-8"
    ) == payload


def test_guide_save_validation_keeps_preview(guide_client):
    client, cfg, _monkeypatch = guide_client
    response = client.post(
        "/archive/guide",
        data={"path": PATH, "url": "ftp://example.org/guide", "text": "text"},
    )
    assert response.status_code == 400
    assert "guide URL scheme must be http or https" in response.text
    assert "text" in response.text
    assert not (cfg.archive_root / PATH / "GETTING_STARTED.txt").exists()


def test_entry_detail_path_errors(guide_client):
    client, _cfg, _monkeypatch = guide_client
    invalid = client.get("/archive/entry?path=../escape")
    assert invalid.status_code == 400
    assert "invalid entry path" in invalid.text
    missing = client.get("/archive/entry?path=01_Collections/Amiga/Missing")
    assert missing.status_code == 404
    assert "entry folder not found" in missing.text


def test_download_form_and_api_accept_optional_guide_url(guide_client):
    client, _cfg, _monkeypatch = guide_client
    page = client.get("/")
    assert 'name="guide_url"' in page.text
    assert "Getting started URL (optional)" in page.text

    form = client.post(
        "/downloads",
        data={
            "url": "https://example.org/pi4000.img.xz",
            "guide_url": GUIDE_URL,
            "title": "Pi4000",
        },
        follow_redirects=False,
    )
    assert form.status_code == 303
    job = client.app.state.queue.list_jobs()[0]
    assert job["guide_url"] == GUIDE_URL

    api = client.post(
        "/api/inbox",
        json={
            "url": "https://example.org/second.img.xz",
            "guide_url": f"  {GUIDE_URL}  ",
        },
    )
    assert api.status_code == 202
    assert api.json()["guide_url"] == GUIDE_URL

    invalid_api = client.post(
        "/api/inbox",
        json={"url": "https://example.org/third.img.xz", "guide_url": "ftp://example.org/x"},
    )
    assert invalid_api.status_code == 422

    invalid_form = client.post(
        "/downloads",
        data={
            "url": "https://example.org/fourth.img.xz",
            "guide_url": "http://127.0.0.1/admin",
        },
    )
    assert invalid_form.status_code == 400
    assert "guide URL must target a public address" in invalid_form.text
    assert 'value="http://127.0.0.1/admin"' in invalid_form.text
    assert len(client.app.state.queue.list_jobs()) == 2
