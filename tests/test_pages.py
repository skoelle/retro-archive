# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import json
import re
import time
from html.parser import HTMLParser
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from app import archive_view, backup, db, scanner, sidecar
from app.config import Settings
from app.main import create_app


class _FilterChipParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.chips: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        attributes = {key: value or "" for key, value in attrs}
        if "filter-chip-remove" in attributes.get("class", "").split():
            self.chips.append(attributes)


def _filter_chip_links(text: str) -> list[tuple[str, str]]:
    parser = _FilterChipParser()
    parser.feed(text)
    return [
        (chip.get("aria-label", ""), chip.get("href", ""))
        for chip in parser.chips
    ]


@pytest.fixture
def sample_client(sample_archive, tmp_path, clean_env, fake_aria2):
    cfg = Settings(
        archive_root=sample_archive,
        config_dir=tmp_path / "ui-config",
        backup_dir=tmp_path / "ui-backup",
    )
    app = create_app(cfg, start_background=False, aria2=fake_aria2.client())
    with TestClient(app) as client:
        yield client, cfg, fake_aria2


def test_index_page_has_download_form(client):
    r = client.get("/")
    assert r.status_code == 200
    assert 'action="/downloads"' in r.text
    for name in (
        "url",
        "title",
        "note",
        "force",
        "platform",
        "kind",
        "group",
        "target_device",
    ):
        assert f'name="{name}"' in r.text
    assert "Download again" in r.text
    assert 'list="platform-options"' in r.text
    assert 'list="device-options"' in r.text
    assert "Target device" in r.text and ">optional</small>" in r.text
    assert "Optional categorization" in r.text
    assert 'data-classification-form' in r.text
    assert 'class="download-details"' in r.text
    assert 'class="download-force"' in r.text
    assert 'src="/static/classification.js?v=dev"' in r.text
    assert 'optgroup label="0x · Groups 01–09"' in r.text
    assert '>01 Collections</option>' in r.text
    assert '>Device installation</option>' in r.text
    assert 'value="collection"' in r.text
    assert 'value="01_Collections"' in r.text
    assert 'value="metadata"' in r.text and 'value="07_Metadata"' in r.text
    assert 'value="music"' in r.text and 'value="video"' in r.text
    assert 'value="podcast"' in r.text and ">Podcast</option>" in r.text
    assert 'value="91_media"' in r.text
    assert 'value="photos"' in r.text and 'value="92_Event_Photos"' in r.text
    assert 'value="51_BBS"' in r.text
    assert 'value="52_Sound"' in r.text
    assert 'value="53_Graphics"' in r.text
    assert 'value="54_Documentation"' in r.text
    assert 'value="55_Cheats"' in r.text
    assert 'value="56_Retro_Literature"' in r.text
    assert 'value="57_Novels"' in r.text
    assert 'value="58_Tools"' in r.text
    assert 'value="59_Sourcecode"' in r.text
    assert 'value="93_Retro_Toys"' in r.text
    assert 'value="94_Retro_Series"' in r.text
    assert 'value="13_Device_Packs"' in r.text
    assert 'value="device_pack"' in r.text
    assert "Device pack" in r.text
    assert 'value="book"' in r.text and 'value="documentation"' in r.text
    assert 'value="85_PC_Mods"' in r.text
    assert 'value="86_3D_Print"' in r.text and 'value="model"' in r.text
    assert "3D model" in r.text
    assert "Start download" in r.text


def test_download_form_queues_multiline_urls_as_one_job(client):
    r = client.post(
        "/downloads",
        data={
            "url": "https://example.org/one.zip\nhttps://example.org/two.zip\n",
            "title": "Multi Pack",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    jobs = client.app.state.queue.list_jobs()
    assert len(jobs) == 1
    assert jobs[0]["url"] == "https://example.org/one.zip"
    assert jobs[0]["urls"] == [
        "https://example.org/one.zip",
        "https://example.org/two.zip",
    ]
    page = client.get(r.headers["location"])
    assert page.status_code == 200
    assert "2 URLs: https://example.org/one.zip (+1 more)" in page.text
    assert f'<details class="job-url-list" data-job-id="{jobs[0]["id"]}">' in page.text
    assert "https://example.org/one.zip" in page.text
    assert "https://example.org/two.zip" in page.text


def test_download_form_multi_requires_safe_title(client):
    missing = client.post(
        "/downloads",
        data={"url": "https://example.org/one.zip\nhttps://example.org/two.zip"},
    )
    assert missing.status_code == 400
    assert "title is required for multiple urls" in missing.text
    assert "https://example.org/one.zip\nhttps://example.org/two.zip" in missing.text
    bad = client.post(
        "/downloads",
        data={
            "url": "https://example.org/one.zip\nhttps://example.org/two.zip",
            "title": "bad/name",
        },
    )
    assert bad.status_code == 400
    assert "safe folder name" in bad.text
    assert client.app.state.queue.list_jobs() == []


def test_download_form_queues_plain_job_and_redirects(client):
    r = client.post(
        "/downloads",
        data={
            "url": "https://example.org/new.zip",
            "title": "New File",
            "note": "queued from web",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/?queued=1#downloads"
    jobs = client.app.state.queue.list_jobs()
    assert len(jobs) == 1
    job = jobs[0]
    assert job["url"] == "https://example.org/new.zip"
    assert job["title"] == "New File" and job["note"] == "queued from web"
    assert job["status"] == "queued" and job["category_status"] is None
    page = client.get(r.headers["location"])
    assert page.status_code == 200
    assert 'class="flash success"' in page.text
    assert "Download job #1 queued." in page.text


def test_download_form_queues_job_with_category(client):
    r = client.post(
        "/downloads",
        data={
            "url": "https://example.org/auto.zip",
            "title": "Auto",
            "note": "",
            "platform": "Amiga",
            "kind": "collection",
            "group": "01_Collections",
            "target_device": "Pi400",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    job = client.app.state.queue.list_jobs()[0]
    assert job["platform"] == "Amiga" and job["kind"] == "collection"
    assert job["group"] == "01_Collections"
    assert job["target_device"] == "Pi400"
    assert job["category_status"] == "pending"
    page = client.get(r.headers["location"])
    assert "will be categorized after the download" in page.text


def test_download_form_rejects_invalid_input_and_keeps_values(client):
    r = client.post(
        "/downloads",
        data={
            "url": "https://example.org/a b.zip",
            "title": "<b>Title</b>",
            "note": "keep",
        },
    )
    assert r.status_code == 400
    assert 'class="flash error"' in r.text
    assert "url must not contain whitespace" in r.text
    assert "&lt;b&gt;Title&lt;/b&gt;" in r.text
    assert '>https://example.org/a b.zip</textarea>' in r.text
    assert client.app.state.queue.list_jobs() == []

    partial = client.post(
        "/downloads",
        data={
            "url": "https://example.org/category.zip",
            "platform": "Amiga",
            "kind": "collection",
        },
    )
    assert partial.status_code == 400
    assert "platform, kind and group must be set together" in partial.text
    assert 'value="Amiga"' in partial.text
    assert client.app.state.queue.list_jobs() == []

    device_only = client.post(
        "/downloads",
        data={"url": "https://example.org/device.zip", "target_device": "Pi400"},
    )
    assert device_only.status_code == 400
    assert "target_device requires platform, kind and group" in device_only.text
    assert 'value="Pi400"' in device_only.text
    assert client.app.state.queue.list_jobs() == []


def test_download_form_reports_duplicate(client):
    first = client.post(
        "/downloads",
        data={"url": "https://example.org/dup.zip"},
        follow_redirects=False,
    )
    assert first.status_code == 303
    duplicate = client.post(
        "/downloads",
        data={"url": "https://example.org/dup.zip", "title": "Second"},
    )
    assert duplicate.status_code == 409
    assert 'class="flash error"' in duplicate.text
    assert "already queued or finished as job #1" in duplicate.text
    assert len(client.app.state.queue.list_jobs()) == 1


def test_download_form_force_redownloads_only_done_jobs(client):
    first = client.post(
        "/downloads",
        data={"url": "https://example.org/again.zip"},
        follow_redirects=False,
    )
    assert first.status_code == 303
    active = client.post(
        "/downloads",
        data={"url": "https://example.org/again.zip", "force": "true"},
    )
    assert active.status_code == 409
    assert 'class="download-duplicate-form"' not in active.text
    assert len(client.app.state.queue.list_jobs()) == 1

    with db.session_scope() as conn:
        conn.execute("UPDATE jobs SET status = 'done' WHERE id = 1")
    blocked = client.post(
        "/downloads",
        data={"url": "https://example.org/again.zip", "title": "Again"},
    )
    assert blocked.status_code == 409
    assert 'class="download-duplicate-form"' in blocked.text
    assert 'name="force" value="true"' in blocked.text
    assert 'name="title" value="Again"' in blocked.text
    assert ">Download again</button>" in blocked.text
    forced = client.post(
        "/downloads",
        data={
            "url": "https://example.org/again.zip",
            "title": "Again",
            "force": "true",
        },
        follow_redirects=False,
    )
    assert forced.status_code == 303
    jobs = client.app.state.queue.list_jobs()
    assert len(jobs) == 2
    assert jobs[0]["title"] == "Again" and jobs[0]["status"] == "queued"
    assert jobs[1]["status"] == "done"


def test_dismiss_failed_job_via_htmx_and_redirect(client, cfg):
    queue = client.app.state.queue
    failed, _ = queue.enqueue("https://example.org/failed.zip", title="Failed")
    cancelled, _ = queue.enqueue("https://example.org/cancelled.zip", title="Cancelled")
    done, _ = queue.enqueue("https://example.org/done.zip", title="Done")
    with db.session_scope() as conn:
        conn.execute("UPDATE jobs SET status = 'failed' WHERE id = ?", (failed["id"],))
        conn.execute(
            "UPDATE jobs SET status = 'cancelled' WHERE id = ?", (cancelled["id"],)
        )
        conn.execute("UPDATE jobs SET status = 'done' WHERE id = ?", (done["id"],))
    cfg.inbound_dir.mkdir(parents=True, exist_ok=True)
    inbound_file = cfg.inbound_dir / "failed.zip"
    inbound_file.write_bytes(b"keep")

    r = client.post(f"/jobs/{failed['id']}/dismiss", headers={"HX-Request": "true"})
    assert r.status_code == 200
    assert "<html" not in r.text
    assert "Failed" not in r.text
    assert "Cancelled" in r.text
    assert inbound_file.read_bytes() == b"keep"

    redirect = client.post(f"/jobs/{cancelled['id']}/dismiss", follow_redirects=False)
    assert redirect.status_code == 303
    assert redirect.headers["location"] == "/#downloads"

    refused = client.post(f"/jobs/{done['id']}/dismiss")
    assert refused.status_code == 409
    assert "Only failed or cancelled jobs can be dismissed." in refused.text
    assert client.post("/jobs/999999/dismiss").status_code == 409
    assert [job["id"] for job in queue.list_jobs()] == [done["id"]]


def test_retry_job_via_htmx_redirect_and_conflicts(sample_client):
    client, _cfg, _fake = sample_client
    queue = client.app.state.queue
    failed, _ = queue.enqueue(
        "https://example.org/retry.zip",
        title="Retry Title",
        note="retry note",
        platform="Amiga",
        kind="device_image",
        group="11_Device_Images",
        target_device="Pi400",
    )
    with db.session_scope() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'failed', error = 'boom' WHERE id = ?",
            (failed["id"],),
        )
    retried = client.post(
        f"/jobs/{failed['id']}/retry", headers={"HX-Request": "true"}
    )
    assert retried.status_code == 200
    assert "<html" not in retried.text
    assert "Retry Title" in retried.text
    jobs = queue.list_jobs()
    new_job = next(job for job in jobs if job["id"] != failed["id"])
    assert new_job["status"] == "queued"
    assert new_job["title"] == "Retry Title"
    assert new_job["note"] == "retry note"
    assert new_job["platform"] == "Amiga" and new_job["kind"] == "device_image"
    assert new_job["group"] == "11_Device_Images"
    assert new_job["target_device"] == "Pi400"
    assert next(job for job in jobs if job["id"] == failed["id"])["status"] == "failed"

    cancelled, _ = queue.enqueue("https://example.org/cancelled-retry.zip")
    with db.session_scope() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'cancelled' WHERE id = ?", (cancelled["id"],)
        )
    redirect = client.post(
        f"/jobs/{cancelled['id']}/retry", follow_redirects=False
    )
    assert redirect.status_code == 303
    assert redirect.headers["location"] == "/#downloads"

    refused = client.post(f"/jobs/{new_job['id']}/retry")
    assert refused.status_code == 409
    assert "Only failed or cancelled jobs can be retried." in refused.text
    assert client.post("/jobs/999999/retry").status_code == 404


def test_cancel_job_via_htmx_redirect_and_conflicts(sample_client):
    client, cfg, fake = sample_client
    queue = client.app.state.queue
    queued, _ = queue.enqueue("https://example.org/queued.zip", title="Queued")
    running, _ = queue.enqueue("https://example.org/running.zip", title="Running")
    done, _ = queue.enqueue("https://example.org/done.zip", title="Done")
    fake.statuses["gid-run"] = {"gid": "gid-run", "status": "active"}
    with db.session_scope() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'running', gid = 'gid-run' WHERE id = ?",
            (running["id"],),
        )
        conn.execute("UPDATE jobs SET status = 'done' WHERE id = ?", (done["id"],))
    cfg.inbound_dir.mkdir(parents=True, exist_ok=True)
    partial = cfg.inbound_dir / "partial.zip"
    partial.write_bytes(b"partial")

    cancelled = client.post(
        f"/jobs/{queued['id']}/cancel", headers={"HX-Request": "true"}
    )
    assert cancelled.status_code == 200
    assert "<html" not in cancelled.text
    assert "Queued" in cancelled.text
    assert "cancelled by user" in cancelled.text
    assert {
        job["id"]: job["status"] for job in queue.list_jobs()
    }[queued["id"]] == "cancelled"

    redirect = client.post(f"/jobs/{running['id']}/cancel", follow_redirects=False)
    assert redirect.status_code == 303
    assert redirect.headers["location"] == "/#downloads"
    assert {
        job["id"]: job["status"] for job in queue.list_jobs()
    }[running["id"]] == "cancelled"
    assert partial.read_bytes() == b"partial"

    refused = client.post(f"/jobs/{done['id']}/cancel")
    assert refused.status_code == 409
    assert "Only queued or running jobs can be cancelled." in refused.text
    assert client.post("/jobs/999999/cancel").status_code == 404


def test_inbound_page_lists_items_and_htmx_forms(sample_client):
    client, _cfg, _fake = sample_client
    r = client.get("/inbound")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert '<html lang="en">' in r.text
    assert "Inbound" in r.text and "3 items in _inbound/" in r.text
    for name in ("lone.zip", "Pack Folder", "boot.img", "325 B", "1000 B", "Imported"):
        assert name in r.text
    assert "lone.zip.aria2" not in r.text
    assert '<div id="inbound-panel" hx-indicator="#page-progress">' in r.text
    assert 'hx-post="/inbound/categorize"' in r.text
    assert 'hx-disabled-elt="find button"' in r.text
    assert 'hx-disabled-elt="this"' in r.text
    assert 'hx-target="#inbound-panel"' in r.text
    assert 'name="item" value="lone.zip"' in r.text
    assert 'list="platform-options"' in r.text
    assert 'list="device-options"' in r.text
    assert 'name="target_device"' in r.text
    assert 'name="kind"' in r.text and 'name="group"' in r.text
    assert 'data-classification-form' in r.text
    assert 'class="inbound-form-fields"' in r.text
    assert 'Select kind' in r.text and 'Select target group' in r.text
    assert 'data-device-hint' in r.text and '>optional</small>' in r.text
    assert 'optgroup label="0x · Groups 01–09"' in r.text
    assert '>01 Collections</option>' in r.text
    assert '>Device installation</option>' in r.text
    assert 'src="/static/classification.js?v=dev"' in r.text
    assert 'value="collection"' in r.text and 'value="01_Collections"' in r.text
    assert 'value="metadata"' in r.text and 'value="07_Metadata"' in r.text
    assert 'value="music"' in r.text and 'value="video"' in r.text
    assert 'value="podcast"' in r.text and ">Podcast</option>" in r.text
    assert 'value="91_media"' in r.text
    assert 'value="photos"' in r.text and 'value="92_Event_Photos"' in r.text
    assert 'value="51_BBS"' in r.text
    assert 'value="52_Sound"' in r.text
    assert 'value="53_Graphics"' in r.text
    assert 'value="54_Documentation"' in r.text
    assert 'value="55_Cheats"' in r.text
    assert 'value="56_Retro_Literature"' in r.text
    assert 'value="57_Novels"' in r.text
    assert 'value="58_Tools"' in r.text
    assert 'value="59_Sourcecode"' in r.text
    assert 'value="93_Retro_Toys"' in r.text
    assert 'value="94_Retro_Series"' in r.text
    assert 'value="13_Device_Packs"' in r.text
    assert 'value="device_pack"' in r.text
    assert "Device pack" in r.text
    assert 'value="book"' in r.text and 'value="documentation"' in r.text
    assert 'value="85_PC_Mods"' in r.text
    assert 'value="86_3D_Print"' in r.text and 'value="model"' in r.text
    assert "3D model" in r.text
    assert 'hx-get="/partials/inbound"' in r.text
    assert "/static/vendor/htmx.min.js" in r.text


def test_inbound_page_shows_hidden_prefixed_item(sample_client):
    client, cfg, _fake = sample_client
    (cfg.inbound_dir / "_name.zip").write_bytes(b"hidden-prefix")
    (cfg.inbound_dir / ".DS_Store").write_bytes(b"metadata")
    r = client.get("/inbound")
    assert r.status_code == 200
    assert 'name="item" value="_name.zip"' in r.text
    assert ".DS_Store" not in r.text


def test_inbound_partial_returns_fragment(sample_client):
    client, _cfg, _fake = sample_client
    r = client.get("/partials/inbound")
    assert r.status_code == 200
    assert '<div id="inbound-panel" hx-indicator="#page-progress">' in r.text
    assert "<html" not in r.text
    assert "lone.zip" in r.text


def test_categorize_via_page_moves_item_and_updates_panel(sample_client):
    client, cfg, _fake = sample_client
    r = client.post(
        "/inbound/categorize",
        data={
            "item": "lone.zip",
            "platform": "Amiga",
            "kind": "collection",
            "group": "01_Collections",
        },
    )
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "Categorized lone into 01_Collections/Amiga/lone." in r.text
    assert 'class="flash success"' in r.text
    assert 'name="item" value="lone.zip"' not in r.text
    assert "boot.img" in r.text
    target = cfg.archive_root / "01_Collections" / "Amiga" / "lone"
    assert (target / "lone.zip").is_file()
    assert sidecar.read_meta(target)["title"] == "lone"
    assert not (cfg.inbound_dir / "lone.zip").exists()
    page = client.get("/inbound")
    assert 'name="item" value="lone.zip"' not in page.text
    assert "2 items in _inbound/" in page.text
    found = client.get("/search?q=lone")
    assert "1 result found." in found.text and "lone" in found.text


def test_categorize_conflict_message_keeps_item(sample_client):
    client, cfg, _fake = sample_client
    target = cfg.archive_root / "01_Collections" / "Amiga" / "lone"
    target.mkdir(parents=True)
    sentinel = target / "keep.txt"
    sentinel.write_text("existing", encoding="utf-8")
    r = client.post(
        "/inbound/categorize",
        data={
            "item": "lone.zip",
            "platform": "Amiga",
            "kind": "collection",
            "group": "01_Collections",
            "target_device": "Pi400",
        },
    )
    assert r.status_code == 200
    assert 'class="flash error"' in r.text
    assert "target already exists" in r.text
    assert 'name="item" value="lone.zip"' in r.text
    assert r.text.count('<li class="inbound-item has-error">') == 1
    assert 'value="Amiga"' in r.text
    assert '<option value="collection" selected>' in r.text
    assert '<option value="01_Collections" selected>' in r.text
    assert 'value="Pi400"' in r.text
    assert r.text.count('value=""') >= 4
    assert (cfg.inbound_dir / "lone.zip").is_file()
    assert sentinel.read_text(encoding="utf-8") == "existing"


def test_categorize_validation_error_message(sample_client):
    client, cfg, _fake = sample_client
    r = client.post(
        "/inbound/categorize",
        data={
            "item": "lone.zip",
            "platform": "../escape",
            "kind": "collection",
            "group": "01_Collections",
            "target_device": "Pi400",
        },
    )
    assert r.status_code == 200
    assert "platform contains invalid characters" in r.text
    assert r.text.count('<li class="inbound-item has-error">') == 1
    assert 'value="../escape"' in r.text
    assert '<option value="collection" selected>' in r.text
    assert '<option value="01_Collections" selected>' in r.text
    assert 'value="Pi400"' in r.text
    assert (cfg.inbound_dir / "lone.zip").is_file()


def test_search_page_and_filters(sample_client):
    client, _cfg, _fake = sample_client
    r = client.get("/search")
    assert r.status_code == 200
    assert '<html lang="en">' in r.text
    assert "4 results found." in r.text
    assert "117.7 MB total." in r.text
    for title in ("AmigaVision 2024", "DOSBox Staging", "MiSTer Image Pack", "ReDream"):
        assert title in r.text
    assert 'hx-get="/search"' in r.text
    assert 'hx-get="/partials/search"' not in r.text
    assert 'hx-target="#search-results"' in r.text
    assert 'hx-replace-url="true"' in r.text
    assert 'hx-trigger="input changed delay:300ms, search"' in r.text
    assert 'hx-disabled-elt="find button"' in r.text
    assert 'href="/search">Clear filters</a>' in r.text
    assert 'name="platform"' in r.text and 'value="Amiga"' in r.text
    assert 'name="kind"' in r.text and 'value="collection"' in r.text
    assert 'name="device"' in r.text and "All devices" in r.text

    htmx = client.get("/search?q=Ami", headers={"HX-Request": "true"})
    assert htmx.status_code == 200
    assert "<html" not in htmx.text
    assert "1 result found." in htmx.text and "<mark>Ami</mark>gaVision 2024" in htmx.text
    assert 'id="search-filter-controls"' in htmx.text
    assert 'hx-swap-oob="innerHTML"' in htmx.text
    assert 'aria-label="Quick filters"' in htmx.text
    assert 'aria-label="Active filters"' not in htmx.text

    q = client.get("/search?q=Ami")
    assert "1 result found." in q.text and "<mark>Ami</mark>gaVision 2024" in q.text
    assert "ReDream" not in q.text
    platform = client.get("/search?platform=Amiga")
    assert "1 result found." in platform.text and "AmigaVision 2024" in platform.text
    kind = client.get("/search?kind=game")
    assert "1 result found." in kind.text and "ReDream" in kind.text
    missing = client.get("/search?q=zzz")
    assert "No entries match this search." in missing.text


def test_search_partial_results_and_empty_state(sample_client):
    client, _cfg, _fake = sample_client
    r = client.get("/partials/search?q=MiSTer")
    assert r.status_code == 200
    assert "1 result found." in r.text and "<mark>MiSTer</mark> Image Pack" in r.text
    assert "<html" not in r.text
    game = client.get("/partials/search?kind=game")
    assert "ReDream" in game.text and "AmigaVision 2024" not in game.text
    empty = client.get("/partials/search?q=zzz")
    assert "No entries match this search." in empty.text


def test_search_empty_index_uses_archive_empty_state(client):
    r = client.get("/search")
    assert r.status_code == 200
    assert "No entries indexed yet." in r.text


def test_navigation_context_and_active_nav(sample_client):
    client, _cfg, _fake = sample_client
    home = client.get("/")
    assert '<a href="/" class="active" aria-current="page">Downloads</a>' in home.text
    archive = client.get("/archive", params={"group": "02_Games"})
    assert '<a href="/archive" class="active" aria-current="page">Archive</a>' in archive.text
    assert "return_to=/archive%3Fgroup%3D02_Games%23archive-entries" in archive.text
    amiga_anchor = archive_view.platform_anchor("01_Collections", "Amiga")
    platform_archive = client.get(
        "/archive", params={"group": "01_Collections", "platform": "Amiga"}
    )
    assert (
        f"return_to=/archive%3Fgroup%3D01_Collections%26platform%3DAmiga"
        f"%23{amiga_anchor}"
        in platform_archive.text
    )
    search = client.get("/search", params={"q": "Ami"})
    assert '<a href="/search" class="active" aria-current="page">Search</a>' in search.text
    assert "return_to=/search%3Fq%3DAmi" in search.text

    path = "01_Collections/Amiga/AmigaVision"
    entry = client.get(
        "/archive/entry",
        params={"path": path, "return_to": "/search?q=Ami"},
    )
    assert entry.status_code == 200
    assert '<a href="/search?q=Ami">&larr; Back to results</a>' in entry.text
    assert 'href="/archive" class="active" aria-current="page">Archive</a>' in entry.text
    assert 'name="return_to" value="/search?q=Ami"' in entry.text
    assert "return_to=/search%3Fq%3DAmi" in entry.text

    filtered = client.get(
        "/archive/entry",
        params={
            "path": path,
            "return_to": "/archive?group=02_Games#archive-entries",
        },
    )
    assert (
        '<a href="/archive?group=02_Games#archive-entries">&larr; Back to results</a>'
        in filtered.text
    )
    platform_filtered = client.get(
        "/archive/entry",
        params={
            "path": path,
            "return_to": (
                f"/archive?group=01_Collections&platform=Amiga#{amiga_anchor}"
            ),
        },
    )
    assert (
        f'<a href="/archive?group=01_Collections&amp;platform=Amiga#{amiga_anchor}">'
        "&larr; Back to results</a>"
        in platform_filtered.text
    )

    fallback = client.get(
        "/archive/entry",
        params={"path": path, "return_to": "//evil.example/steal"},
    )
    assert fallback.status_code == 200
    assert '<a href="/archive">&larr; Back to archive</a>' in fallback.text
    assert "evil.example" not in fallback.text

    admin = client.get("/admin")
    assert '<a href="/admin" class="active" aria-current="page">Admin</a>' in admin.text


def test_pages_escape_html(sample_archive, tmp_path, clean_env, fake_aria2):
    xss_entry = sample_archive / "02_Games" / "Dreamcast" / "XssEntry"
    xss_entry.mkdir()
    (xss_entry / "meta.yaml").write_text(
        "schema: 1\ntitle: '<script>alert(\"x\")</script>'\nkind: game\nplatform: Dreamcast\n",
        encoding="utf-8",
    )
    inbound_name = "<img src=x onerror=alert(1)>.zip"
    (sample_archive / "_inbound" / inbound_name).write_bytes(b"x")
    cfg = Settings(
        archive_root=sample_archive,
        config_dir=tmp_path / "xss-config",
        backup_dir=tmp_path / "xss-backup",
    )
    app = create_app(cfg, start_background=False, aria2=fake_aria2.client())
    with TestClient(app) as client:
        search = client.get("/search?q=alert")
        assert "<script>alert" not in search.text
        assert (
            "&lt;script&gt;<mark>alert</mark>(&#34;x&#34;)&lt;/script&gt;"
            in search.text
        )
        archive = client.get("/archive")
        assert "<script>alert" not in archive.text
        assert "&lt;script&gt;alert(&#34;x&#34;)&lt;/script&gt;" in archive.text
        inbound = client.get("/inbound")
        assert "<img src=x" not in inbound.text
        assert "&lt;img src=x onerror=alert(1)&gt;.zip" in inbound.text


def test_archive_page_groups_entries_nav_and_htmx(sample_client):
    client, _cfg, _fake = sample_client
    r = client.get("/archive")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert '<html lang="en">' in r.text
    assert "location.reload" not in r.text
    assert "4 entries indexed." in r.text
    assert "Archive total: 117.7 MB." in r.text
    assert '<div id="archive-panel" hx-indicator="#page-progress">' in r.text
    assert 'hx-post="/archive/rescan"' not in r.text
    assert "Rescan" not in r.text
    assert 'hx-disabled-elt="find button"' in r.text
    assert 'class="group-family-key">0x<' in r.text
    assert 'class="group-family-key">1x<' in r.text
    assert 'class="group-family-key">8x<' in r.text
    assert 'data-group="01_Collections"' in r.text
    assert ">Collections<" in r.text
    assert ">Amiga<" in r.text
    assert 'class="group-icon group-icon-collection"' in r.text
    assert "1 entry" in r.text and "117.7 MB" in r.text
    assert 'data-group="02_Games"' in r.text
    assert 'data-group="11_Device_Images"' in r.text
    assert 'data-group="81_Misc_Emulators"' in r.text
    amiga_anchor = archive_view.platform_anchor("01_Collections", "Amiga")
    assert 'href="/archive?group=01_Collections#archive-entries"' in r.text
    assert (
        f'href="/archive?group=01_Collections&amp;platform=Amiga#{amiga_anchor}"'
        in r.text
    )
    assert f'id="{amiga_anchor}"' in r.text
    assert 'href="/archive?group=81_Misc_Emulators#archive-entries"' in r.text
    assert 'class="group-title-link"' in r.text
    assert 'id="archive-entries"' in r.text
    for text in (
        "AmigaVision 2024",
        "01_Collections/Amiga/AmigaVision",
        "ReDream",
        "MiSTer Image Pack",
        "DOSBox Staging",
    ):
        assert text in r.text
    home = client.get("/")
    cards = home.text.split('<section class="cards">', 1)[1].split("</section>", 1)[0]
    card_hrefs = ["/inbound", "/archive", "/search", "/admin"]
    assert cards.count('class="card card-link"') == 4
    positions = [cards.index(f'href="{href}"') for href in card_hrefs]
    assert positions == sorted(positions)
    assert '<a href="/archive">Archive</a>' in home.text


def test_archive_partial_returns_fragment(sample_client):
    client, _cfg, _fake = sample_client
    r = client.get("/partials/archive")
    assert r.status_code == 200
    assert '<div id="archive-panel" hx-indicator="#page-progress">' in r.text
    assert "<html" not in r.text
    assert "4 entries indexed." in r.text
    assert "AmigaVision 2024" in r.text
    assert 'hx-post="/archive/rescan"' not in r.text


def test_archive_group_families_and_icons_include_5x(sample_client):
    client, _cfg, _fake = sample_client
    with db.session_scope() as conn:
        conn.execute(
            "INSERT INTO entries (path, folder_name, title, kind, platform, size_bytes) "
            "VALUES ('51_BBS/Windows/PCBoard', 'PCBoard', 'PCBoard', 'other', 'Windows', 4096)"
        )
    partial = client.get("/partials/archive")
    assert partial.status_code == 200
    assert "5 entries indexed." in partial.text
    keys = ("0x", "1x", "5x", "8x")
    positions = [partial.text.index(f'class="group-family-key">{key}<') for key in keys]
    assert positions == sorted(positions)
    assert 'data-group="51_BBS"' in partial.text
    assert ">BBS<" in partial.text
    assert 'class="group-icon group-icon-bbs"' in partial.text
    assert 'class="group-icon group-icon-emulator"' in partial.text
    assert 'class="group-family-stats"' in partial.text
    assert "Archive total: 117.7 MB." in partial.text


def test_archive_pagination(sample_client):
    client, _cfg, _fake = sample_client
    with db.session_scope() as conn:
        conn.executemany(
            "INSERT INTO entries (path, folder_name, title, kind, platform, size_bytes) "
            "VALUES (?, ?, ?, 'other', 'Platform', 1024)",
            [
                (
                    f"99_Extra/Platform/Entry{index:02d}",
                    f"Entry{index:02d}",
                    f"Extra {index:02d}",
                )
                for index in range(51)
            ],
        )
    first = client.get("/partials/archive")
    assert first.status_code == 200
    assert "55 entries indexed." in first.text
    assert "Showing 1&ndash;50 of 55." in first.text
    assert 'data-group="99_Extra"' in first.text
    assert ">Extra<" in first.text
    assert ">Platform<" in first.text
    assert 'group-icon-fallback">99<' in first.text
    assert "51 entries" in first.text and "51.0 KB" in first.text
    assert "offset=50" in first.text and ">Next<" in first.text
    assert ">Previous<" not in first.text
    second = client.get("/partials/archive?offset=50")
    assert "55 entries indexed." in second.text
    assert "Showing 51&ndash;55 of 55." in second.text
    assert "Extra 50" in second.text
    assert ">Previous<" in second.text
    assert ">Next<" not in second.text
    empty = client.get("/partials/archive?offset=100")
    assert "55 entries indexed." in empty.text
    assert "No entries on this page." in empty.text
    filtered = client.get("/partials/archive?no_guide=1")
    assert "Showing 1&ndash;50 of 55." in filtered.text
    assert "no_guide=1" in filtered.text

    grouped = client.get("/partials/archive", params={"group": "99_Extra"})
    assert grouped.status_code == 200
    assert "51 entries indexed." in grouped.text
    assert "Extra 00" in grouped.text
    assert "Extra 50" not in grouped.text
    assert "offset=50&amp;group=99_Extra" in grouped.text
    assert "AmigaVision 2024" not in grouped.text
    grouped_second = client.get(
        "/partials/archive", params={"group": "99_Extra", "offset": 50}
    )
    assert "Extra 50" in grouped_second.text

    platform_filtered = client.get(
        "/partials/archive",
        params={"group": "99_Extra", "platform": "Platform", "offset": 50},
    )
    assert "51 entries indexed." in platform_filtered.text
    assert "offset=0&amp;group=99_Extra&amp;platform=Platform" in platform_filtered.text


def test_archive_group_filter_and_empty_group(sample_client):
    client, _cfg, _fake = sample_client
    filtered = client.get("/partials/archive", params={"group": "02_Games"})
    assert filtered.status_code == 200
    assert "1 entry indexed." in filtered.text
    assert "ReDream" in filtered.text
    assert "AmigaVision 2024" not in filtered.text
    assert "All entries" in filtered.text
    assert "group 02_Games" in filtered.text
    assert 'class="archive-group active"' in filtered.text

    full = client.get("/archive", params={"group": "02_Games"})
    assert full.status_code == 200
    assert "1 entry indexed." in full.text
    assert "ReDream" in full.text
    assert "AmigaVision 2024" not in full.text

    empty = client.get("/partials/archive", params={"group": "99_Other"})
    assert empty.status_code == 200
    assert "No entries in this group." in empty.text
    assert "All entries" in empty.text


def test_archive_platform_highlight_without_filtering(sample_client):
    client, _cfg, _fake = sample_client
    with db.session_scope() as conn:
        conn.executemany(
            "INSERT INTO entries (path, folder_name, title, kind, platform, size_bytes) "
            "VALUES (?, ?, ?, 'collection', ?, 0)",
            [
                (
                    "01_Collections/Atari ST/AtariDemo",
                    "AtariDemo",
                    "Atari Demo",
                    "Atari ST",
                ),
                (
                    "01_Collections/General/NoPlatform",
                    "NoPlatform",
                    "No Platform",
                    "",
                ),
            ],
        )

    atari_anchor = archive_view.platform_anchor("01_Collections", "Atari ST")
    unassigned_anchor = archive_view.platform_anchor("01_Collections", "")
    amiga_anchor = archive_view.platform_anchor("01_Collections", "Amiga")
    overview = client.get("/partials/archive")
    assert (
        f'href="/archive?group=01_Collections&amp;platform=Atari%20ST#{atari_anchor}"'
        in overview.text
    )
    assert (
        f'href="/archive?group=01_Collections&amp;platform=#{unassigned_anchor}"'
        in overview.text
    )

    highlighted = client.get(
        "/partials/archive", params={"group": "01_Collections", "platform": "Amiga"}
    )
    assert highlighted.status_code == 200
    assert "3 entries indexed." in highlighted.text
    assert "AmigaVision 2024" in highlighted.text
    assert "Atari Demo" in highlighted.text
    assert "No Platform" in highlighted.text
    assert "group 01_Collections" in highlighted.text
    assert "<strong>Highlighted platform</strong>: Amiga" in highlighted.text
    assert "Clear highlight" not in highlighted.text
    assert 'href="/archive?group=01_Collections#archive-entries"' in highlighted.text
    assert f'id="{amiga_anchor}"' in highlighted.text
    assert highlighted.text.count('aria-current="true"') == 1
    assert highlighted.text.count("platform-highlight") == 1
    assert 'class="archive-group active"' in highlighted.text

    group_only = client.get(
        "/partials/archive", params={"group": "01_Collections"}
    )
    assert "3 entries indexed." in group_only.text
    assert "AmigaVision 2024" in group_only.text
    assert "Atari Demo" in group_only.text
    assert "No Platform" in group_only.text
    assert "Highlighted platform" not in group_only.text
    assert "Clear highlight" not in group_only.text
    assert group_only.text.count('aria-current="true"') == 1
    assert "platform-highlight" not in group_only.text

    unassigned = client.get(
        "/partials/archive", params={"group": "01_Collections", "platform": ""}
    )
    assert "3 entries indexed." in unassigned.text
    assert "AmigaVision 2024" in unassigned.text
    assert "No Platform" in unassigned.text
    assert "<strong>Highlighted platform</strong>: Unassigned" in unassigned.text
    assert "Clear highlight" not in unassigned.text
    assert f'id="{unassigned_anchor}"' in unassigned.text
    assert unassigned.text.count('aria-current="true"') == 1
    assert unassigned.text.count("platform-highlight") == 1

    platform_only = client.get("/partials/archive", params={"platform": "Atari ST"})
    assert "6 entries indexed." in platform_only.text
    assert "Atari Demo" in platform_only.text
    assert "Highlighted platform" not in platform_only.text

    empty = client.get(
        "/partials/archive", params={"group": "99_Other", "platform": "Amiga"}
    )
    assert "No entries in this group." in empty.text
    assert "group and platform" not in empty.text


def test_archive_platform_link_jumps_to_later_page(sample_client):
    client, _cfg, _fake = sample_client
    with db.session_scope() as conn:
        conn.executemany(
            "INSERT INTO entries (path, folder_name, title, kind, platform, size_bytes) "
            "VALUES (?, ?, ?, 'collection', 'Amiga', 0)",
            [
                (
                    f"01_Collections/Amiga/Bulk{index:02d}",
                    f"Bulk{index:02d}",
                    f"Bulk {index:02d}",
                )
                for index in range(55)
            ],
        )
        conn.execute(
            "INSERT INTO entries (path, folder_name, title, kind, platform, size_bytes) "
            "VALUES ('01_Collections/Atari ST/AtariDemo', 'AtariDemo', "
            "'Atari Demo', 'collection', 'Atari ST', 0)"
        )

    atari_anchor = archive_view.platform_anchor("01_Collections", "Atari ST")
    overview = client.get("/partials/archive")
    assert (
        f'href="/archive?offset=50&amp;group=01_Collections'
        f'&amp;platform=Atari%20ST#{atari_anchor}"'
        in overview.text
    )

    target_page = client.get(
        "/partials/archive",
        params={"offset": 50, "group": "01_Collections", "platform": "Atari ST"},
    )
    assert f'id="{atari_anchor}"' in target_page.text
    assert "platform-highlight" in target_page.text
    assert "Atari Demo" in target_page.text


def test_admin_rescan_runs_in_background_and_updates_counters(
    sample_client, sample_archive
):
    client, _cfg, _fake = sample_client
    initial = client.get("/admin")
    assert "4 entries indexed" in initial.text
    assert "New After Rescan" not in initial.text

    folder = sample_archive / "01_Collections" / "Amiga" / "NewEntry"
    folder.mkdir()
    (folder / "meta.yaml").write_text(
        "schema: 1\ntitle: \"New After Rescan\"\nkind: tool\nplatform: Amiga\n"
        "size_bytes: 2048\n",
        encoding="utf-8",
    )
    stale = client.get("/partials/admin")
    assert "4 entries indexed" in stale.text
    assert "New After Rescan" not in stale.text

    started = client.post("/admin/rescan")
    assert started.status_code == 200
    assert "Rescan started." in started.text
    assert 'hx-get="/partials/admin"' in started.text
    assert 'hx-trigger="load delay:500ms"' in started.text

    updated = started
    for _ in range(100):
        updated = client.get("/partials/admin")
        if "Rescan finished: 5 entries indexed." in updated.text:
            break
        time.sleep(0.01)
    assert "Rescan finished: 5 entries indexed." in updated.text
    assert "5 entries indexed" in updated.text
    assert re.search(
        r'Last scan: <time datetime="[^"]+">'
        r"\d{4}-\d{2}-\d{2} \d{2}:\d{2} [A-Z]+</time>",
        updated.text,
    )
    assert 'class="flash success"' in updated.text
    archive = client.get("/archive")
    assert "5 entries indexed." in archive.text
    assert "New After Rescan" in archive.text
    assert "2 entries" in archive.text


def test_admin_rescan_failure_reports_message(sample_client, monkeypatch):
    client, _cfg, _fake = sample_client

    def fail_rebuild(archive_root, issues=None):
        raise RuntimeError("boom")

    monkeypatch.setattr("app.scanner.rebuild_index", fail_rebuild)
    started = client.post("/admin/rescan")
    assert started.status_code == 200
    assert "Rescan started." in started.text
    updated = started
    for _ in range(100):
        updated = client.get("/partials/admin")
        if "Rescan failed" in updated.text:
            break
        time.sleep(0.01)
    assert "Rescan failed; see logs." in updated.text
    assert 'class="flash error"' in updated.text
    assert 'hx-trigger="load delay:500ms"' not in updated.text


def test_admin_rescan_missing_root_keeps_index(sample_client, tmp_path):
    client, cfg, _fake = sample_client
    initial = client.get("/admin")
    assert "4 entries indexed" in initial.text

    cfg.archive_root = tmp_path / "missing-archive"
    started = client.post("/admin/rescan")
    assert started.status_code == 200
    assert "Rescan started." in started.text
    updated = started
    for _ in range(100):
        updated = client.get("/partials/admin")
        if "Rescan failed" in updated.text:
            break
        time.sleep(0.01)
    assert "Rescan failed: archive root not available, index kept." in updated.text
    assert "0 entries indexed" not in updated.text
    assert 'class="flash error"' in updated.text
    assert "4 entries indexed" in updated.text
    archive = client.get("/archive")
    assert "4 entries indexed." in archive.text
    assert "AmigaVision 2024" in archive.text
    assert 'hx-trigger="load delay:500ms"' not in updated.text


def test_entry_page_copy_buttons_neighbors_and_dates(sample_client):
    client, cfg, _fake = sample_client
    path = "01_Collections/Amiga/AmigaVision"
    page = client.get("/archive/entry", params={"path": path})
    assert page.status_code == 200
    assert 'data-copy-text="01_Collections/Amiga/AmigaVision"' in page.text
    assert 'data-copy-text="https://example.org/amigavision.7z"' in page.text
    assert ">Copy path</button>" in page.text and ">Copy URL</button>" in page.text
    assert '<time datetime="2026-12-24">24 Dec 2026</time>' in page.text
    assert 'aria-label="Entries in this group and platform"' not in page.text

    other = cfg.archive_root / "01_Collections" / "Amiga" / "AmigaTools"
    other.mkdir()
    (other / "meta.yaml").write_text(
        "schema: 1\ntitle: \"AmigaTools\"\nkind: tool\nplatform: Amiga\n",
        encoding="utf-8",
    )
    assert scanner.rebuild_index(cfg.archive_root) == 5
    page = client.get("/archive/entry", params={"path": path})
    assert 'aria-label="Entries in this group and platform"' in page.text
    assert "&larr; AmigaTools" in page.text
    assert "/archive/entry?path=01_Collections/Amiga/AmigaTools" in page.text
    other_page = client.get(
        "/archive/entry", params={"path": "01_Collections/Amiga/AmigaTools"}
    )
    assert "AmigaVision 2024 &rarr;" in other_page.text
    assert "/archive/entry?path=01_Collections/Amiga/AmigaVision" in other_page.text


def test_archive_edit_page_prefills_and_links(sample_client):
    client, _cfg, _fake = sample_client
    archive = client.get("/archive")
    assert "/archive/edit?path=" in archive.text
    assert ">Edit</a>" in archive.text
    assert '<span class="badge no-usb-flag">No USB</span>' in archive.text

    path = "01_Collections/Amiga/AmigaVision"
    r = client.get(f"/archive/edit?path={path}")
    assert r.status_code == 200
    assert '<html lang="en">' in r.text
    assert "<h1>Edit</h1>" in r.text
    assert 'name="path" value="01_Collections/Amiga/AmigaVision"' in r.text
    assert 'name="title" value="AmigaVision 2024"' in r.text
    assert 'name="platform" value="Amiga"' in r.text
    assert 'list="platform-options"' in r.text
    assert '<option value="collection" selected>Collection</option>' in r.text
    assert '<option value="folder" selected>Folder</option>' in r.text
    assert 'class="edit-section"' in r.text
    assert 'class="edit-grid"' in r.text
    assert 'class="edit-option"' in r.text
    assert 'name="tags" value="amiga, aga"' in r.text
    assert 'name="notes"' in r.text and "AGA demo pack" in r.text
    assert 'name="no_usb" value="true" checked' in r.text
    assert "Amiga" in r.text and "117.7 MB" in r.text
    assert "location.reload" not in r.text


def test_archive_edit_requires_target_device_for_installation(sample_client):
    client, cfg, _fake = sample_client
    folder = cfg.archive_root / "12_Device_Installations" / "macOS" / "FS-UAE"
    folder.mkdir(parents=True)
    (folder / "meta.yaml").write_text(
        "schema: 1\ntitle: FS-UAE\nkind: device_installation\nplatform: Amiga\n"
        "target_device: macOS\npackaging: folder\n",
        encoding="utf-8",
    )
    page = client.get(
        "/archive/edit", params={"path": "12_Device_Installations/macOS/FS-UAE"}
    )
    assert page.status_code == 200
    assert '<option value="device_installation" selected>Device installation</option>' in page.text
    assert '<option value="folder" selected>Folder</option>' in page.text
    assert "is-required" in page.text
    assert ">required</small>" in page.text
    assert 'name="target_device"' in page.text
    target_input = page.text.split('name="target_device"', 1)[1].split(">", 1)[0]
    assert "required" in target_input


def test_search_device_filter_and_badge(sample_client):
    client, _cfg, _fake = sample_client
    with db.session_scope() as conn:
        conn.execute(
            "UPDATE entries SET target_device = 'MiSTer' "
            "WHERE path = '11_Device_Images/MiSTer/ImagePack'"
        )
        conn.execute(
            "UPDATE entries_fts SET target_device = 'MiSTer' "
            "WHERE rowid = (SELECT id FROM entries WHERE path = '11_Device_Images/MiSTer/ImagePack')"
        )
    page = client.get("/search")
    assert 'name="device"' in page.text
    assert 'value="MiSTer"' in page.text
    filtered = client.get("/search?device=MiSTer")
    assert "1 result found." in filtered.text and "MiSTer Image Pack" in filtered.text
    assert '<span class="badge entry-device">MiSTer</span>' in filtered.text
    none = client.get("/search?device=Pi400")
    assert "No entries match this search." in none.text
    partial = client.get("/partials/search?device=MiSTer")
    assert "1 result found." in partial.text
    assert '<span class="badge entry-device">MiSTer</span>' in partial.text


def test_admin_system_status_and_device_overview(sample_client):
    client, cfg, fake = sample_client
    fake.statuses["active-gid"] = {"gid": "active-gid", "status": "active"}
    fake.statuses["waiting-gid"] = {"gid": "waiting-gid", "status": "waiting"}
    with db.session_scope() as conn:
        conn.execute(
            "UPDATE entries SET target_device = 'MiSTer' "
            "WHERE path = '11_Device_Images/MiSTer/ImagePack'"
        )

    page = client.get("/admin")
    assert page.status_code == 200
    assert "<h1>Admin</h1>" in page.text
    assert "System status" in page.text
    assert str(cfg.archive_root) in page.text
    assert str(cfg.config_dir) in page.text
    assert str(cfg.db_path) in page.text
    assert ">ready<" in page.text
    assert "1 active, 1 waiting" in page.text
    assert "Metadata issues (1)" in page.text
    assert "02_Games/PS2/Broken" in page.text
    assert "Last scan:" in page.text
    assert 'hx-post="/admin/rescan"' in page.text
    assert 'hx-indicator="#page-progress"' in page.text
    assert 'hx-disabled-elt="this"' in page.text
    assert "Target devices in archive" in page.text
    assert "<strong>MiSTer</strong>" in page.text
    assert '>1 entry</span>' in page.text
    assert "Configured devices" not in page.text
    assert "devices.yaml" not in page.text

    fake.transport_error = RuntimeError("aria2 down")
    unreachable = client.get("/admin")
    assert unreachable.status_code == 200
    assert "unreachable" in unreachable.text


def test_admin_devices_empty_state(sample_client):
    client, _cfg, _fake = sample_client
    page = client.get("/admin")
    assert page.status_code == 200
    assert "No target_device values in archive yet." in page.text
    assert "Possible spelling variants" not in page.text


def test_admin_backup_status_and_manual_backup(sample_client):
    client, cfg, _fake = sample_client
    initial = client.get("/admin")
    assert initial.status_code == 200
    assert "Backups" in initial.text
    assert "No backup yet" in initial.text
    assert "Last error" in initial.text
    assert "Next scheduled run" in initial.text
    assert 'hx-post="/admin/backup"' in initial.text
    assert 'hx-target="#admin-panel"' in initial.text

    started = client.post("/admin/backup")
    assert started.status_code == 200
    files = sorted(cfg.backup_dir.glob("archive-????????-??????.db"))
    assert len(files) == 1
    assert files[0].name in started.text
    assert "Backup created:" in started.text
    assert "<dt>Last successful backup</dt>" in started.text

    refreshed = client.get("/admin")
    assert files[0].name in refreshed.text
    assert "<dt>Last error</dt>" in refreshed.text


@pytest.mark.parametrize(
    ("backup_keep", "expected", "absent"),
    [
        (0, "keeping all days (one file per day)", "keep 0 days"),
        (3, "keep 3 days", "keeping all days"),
    ],
)
def test_admin_backup_note_renders_keep_setting(
    sample_archive, tmp_path, clean_env, fake_aria2, backup_keep, expected, absent
):
    cfg = Settings(
        archive_root=sample_archive,
        config_dir=tmp_path / f"backup-note-{backup_keep}-config",
        backup_dir=tmp_path / f"backup-note-{backup_keep}-backup",
        backup_keep=backup_keep,
    )
    app = create_app(cfg, start_background=False, aria2=fake_aria2.client())

    with TestClient(app) as client:
        page = client.get("/admin")

    assert page.status_code == 200
    assert expected in page.text
    assert absent not in page.text


def test_admin_backup_status_shows_last_error(sample_client, monkeypatch):
    client, cfg, _fake = sample_client
    monkeypatch.setattr(backup, "_verify_backup", lambda path: False)

    failed = client.post("/admin/backup")

    assert failed.status_code == 200
    assert "Backup integrity check failed" in failed.text
    assert "<dt>Last error</dt>" in failed.text
    assert "Backup integrity check failed" in client.get("/admin").text
    assert not list(cfg.backup_dir.glob("archive-????????-??????.db"))


def test_admin_backup_button_rejects_concurrent_run(sample_client, monkeypatch):
    client, cfg, _fake = sample_client

    async def busy(settings, status, lock, *, now=None):
        return None, False

    monkeypatch.setattr(backup, "run_backup_now", busy)

    response = client.post("/admin/backup")

    assert response.status_code == 200
    assert "Backup is already running." in response.text
    assert not list(cfg.backup_dir.glob("archive-????????-??????.db"))


def test_admin_merges_device_spelling_variants(sample_client):
    client, cfg, _fake = sample_client
    amiga = cfg.archive_root / "01_Collections" / "Amiga" / "AmigaVision"
    redream = cfg.archive_root / "02_Games" / "Dreamcast" / "ReDream"
    sidecar.update_meta(amiga, {"target_device": "mister"})
    sidecar.update_meta(redream, {"target_device": "MiSTer"})
    assert scanner.rebuild_index(cfg.archive_root) == 4

    page = client.get("/admin")
    assert "Possible spelling variants" in page.text
    assert "Merge spellings" in page.text
    assert 'action="/admin/devices/merge"' in page.text
    assert 'hx-post="/admin/devices/merge"' in page.text
    assert 'hx-disabled-elt="find button"' in page.text
    assert "Merge all listed spellings into the selected spelling?" in page.text
    assert "<code>MiSTer</code>" in page.text and "<code>mister</code>" in page.text
    assert '<option value="MiSTer" selected>MiSTer (1)</option>' in page.text
    assert '<option value="mister" >mister (1)</option>' in page.text or (
        '<option value="mister">mister (1)</option>' in page.text
    )

    merged = client.post("/admin/devices/merge", data={"target_device": "MiSTer"})
    assert merged.status_code == 200
    assert "Device spelling merge applied: 1 updated, 1 failed." in merged.text
    assert "01_Collections/Amiga/AmigaVision" in merged.text
    assert "02_Games/PS2/Broken" in merged.text
    assert sidecar.read_meta(amiga)["target_device"] == "MiSTer"
    assert sidecar.read_meta(amiga)["custom_key"] == "keep me"
    assert sidecar.read_meta(redream)["target_device"] == "MiSTer"
    refreshed = client.get("/admin")
    assert "Possible spelling variants" not in refreshed.text

    invalid = client.post("/admin/devices/merge", data={"target_device": "Unknown"})
    assert invalid.status_code == 200
    assert "Choose an existing device spelling variant." in invalid.text


def test_admin_device_backfill_preview_and_assign(sample_client):
    client, cfg, _fake = sample_client
    with db.session_scope() as conn:
        conn.execute(
            "UPDATE entries SET target_device = 'MiSTer' "
            "WHERE path = '11_Device_Images/MiSTer/ImagePack'"
        )
    package = cfg.archive_root / "11_Device_Images" / "MiSTer" / "ImagePack"
    manual = cfg.archive_root / "11_Device_Images" / "Amiga" / "ManualImage"
    manual.mkdir(parents=True)
    (manual / "meta.yaml").write_text(
        "schema: 1\ntitle: Manual Image\nkind: device_image\nplatform: Amiga\n",
        encoding="utf-8",
    )
    before = (package / "meta.yaml").read_bytes()
    manual_before = (manual / "meta.yaml").read_bytes()

    admin = client.get("/admin")
    assert admin.status_code == 200
    assert '<a href="/admin" class="active" aria-current="page">Admin</a>' in admin.text
    assert "Device backfill" in admin.text
    assert 'action="/admin/backfill-devices/preview"' in admin.text
    assert 'hx-disabled-elt="find button"' in admin.text
    assert '<option value="MiSTer"></option>' in admin.text
    archive_page = client.get("/archive")
    assert "Device backfill" not in archive_page.text

    preview = client.post("/admin/backfill-devices/preview")
    assert preview.status_code == 200
    assert "2 device_image entries need a target device" in preview.text
    assert "11_Device_Images/MiSTer/ImagePack" in preview.text
    assert "11_Device_Images/Amiga/ManualImage" in preview.text
    assert "Apply assignments" in preview.text
    assert "Suggested" not in preview.text and "No match" not in preview.text
    assert (package / "meta.yaml").read_bytes() == before
    assert (manual / "meta.yaml").read_bytes() == manual_before

    applied = client.post(
        "/admin/backfill-devices/apply",
        data={
            "path": [
                "11_Device_Images/MiSTer/ImagePack",
                "11_Device_Images/Amiga/ManualImage",
            ],
            "device": ["mister", "Pi400"],
        },
    )
    assert applied.status_code == 200
    assert "Device assignments applied: 2 updated" in applied.text
    assert "11_Device_Images/MiSTer/ImagePack" in applied.text
    assert "11_Device_Images/Amiga/ManualImage" in applied.text
    assert sidecar.read_meta(package)["target_device"] == "MiSTer"
    assert sidecar.read_meta(manual)["target_device"] == "Pi400"
    assert "Remaining assignments" in applied.text
    assert "0 device_image entries need a target device" in applied.text

    archive = client.get("/archive")
    assert '<span class="badge entry-device">MiSTer</span>' in archive.text
    assert '<span class="badge entry-device">Pi400</span>' in archive.text
    search = client.get("/search?device=MiSTer")
    assert "1 result found." in search.text and "MiSTer Image Pack" in search.text
    search = client.get("/search?device=Pi400")
    assert "1 result found." in search.text and "Manual Image" in search.text
    edit = client.get("/archive/edit?path=11_Device_Images/MiSTer/ImagePack")
    assert 'list="device-options"' in edit.text
    assert '<option value="MiSTer"></option>' in edit.text
    inbound = client.get("/inbound")
    assert 'list="device-options"' in inbound.text
    assert '<option value="MiSTer"></option>' in inbound.text

    again = client.post("/admin/backfill-devices/preview")
    assert "0 device_image entries need a target device" in again.text
    assert "02_Games/PS2/Broken" in again.text

    invalid = client.post(
        "/admin/backfill-devices/apply",
        data={"path": ["11_Device_Images/MiSTer/ImagePack"], "device": []},
    )
    assert "Invalid assignment form." in invalid.text


def test_archive_edit_save_updates_archive_and_search(sample_client):
    client, cfg, _fake = sample_client
    path = "01_Collections/Amiga/AmigaVision"
    r = client.post(
        "/archive/edit",
        data={
            "path": path,
            "title": "Edited Title",
            "kind": "tool",
            "platform": "Amiga",
            "packaging": "image",
            "target_device": "MiSTer",
            "tags": "alpha, beta",
            "notes": "Updated notes",
            "duplicate_of": "",
            "no_usb": "",
            "needs_extract": "true",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    location = r.headers["location"]
    assert location == f"/archive/entry?{urlencode({'path': path, 'updated': '1'})}"
    meta = sidecar.read_meta(cfg.archive_root / path)
    assert meta["title"] == "Edited Title"
    assert meta["kind"] == "tool" and meta["packaging"] == "image"
    assert meta["target_device"] == "MiSTer"
    assert meta["tags"] == ["alpha", "beta"]
    assert meta["notes"] == "Updated notes"
    assert meta["no_usb"] is False and meta["needs_extract"] is True
    assert meta["usb"] is False
    assert meta["custom_key"] == "keep me"

    page = client.get(location)
    assert page.status_code == 200
    assert "Entry updated." in page.text
    assert "Edited Title" in page.text
    assert "Updated notes" in page.text
    assert '<span class="badge no-usb-flag">No USB</span>' not in page.text

    search = client.get("/search?q=Edited")
    assert "1 result found." in search.text and "<mark>Edited</mark> Title" in search.text
    old = client.get("/search?q=2024")
    assert "No entries match this search." in old.text

    edit_page = client.get(f"/archive/edit?path={path}")
    assert 'name="title" value="Edited Title"' in edit_page.text
    assert '<option value="tool" selected>' in edit_page.text
    assert '<option value="image" selected>' in edit_page.text
    assert 'name="tags" value="alpha, beta"' in edit_page.text
    assert 'name="needs_extract" value="true" checked' in edit_page.text
    assert 'name="no_usb" value="true" checked' not in edit_page.text


def test_archive_edit_preserves_return_context(sample_client):
    client, cfg, _fake = sample_client
    path = "01_Collections/Amiga/AmigaVision"
    entry = client.get(
        "/archive/entry", params={"path": path, "return_to": "/search?q=Ami"}
    )
    assert (
        'href="/archive/edit?path=01_Collections/Amiga/AmigaVision'
        '&amp;return_to=/search%3Fq%3DAmi"'
        in entry.text
    )

    edit = client.get(
        "/archive/edit",
        params={"path": path, "return_to": "/search?q=Ami"},
    )
    assert '<input type="hidden" name="return_to" value="/search?q=Ami">' in edit.text
    assert (
        'href="/archive/entry?path=01_Collections%2FAmiga%2FAmigaVision'
        '&amp;return_to=%2Fsearch%3Fq%3DAmi"'
        in edit.text
    )

    invalid = client.post(
        "/archive/edit",
        data={
            "path": path,
            "title": "   ",
            "kind": "collection",
            "platform": "Amiga",
            "packaging": "folder",
            "return_to": "/search?q=Ami",
        },
        follow_redirects=False,
    )
    assert invalid.status_code == 400
    assert '<input type="hidden" name="return_to" value="/search?q=Ami">' in invalid.text
    assert "&amp;return_to=%2Fsearch%3Fq%3DAmi" in invalid.text

    saved = client.post(
        "/archive/edit",
        data={
            "path": path,
            "title": "AmigaVision 2024",
            "kind": "collection",
            "platform": "Amiga",
            "packaging": "folder",
            "target_device": "",
            "tags": "amiga, aga",
            "notes": "AGA demo pack",
            "duplicate_of": "",
            "no_usb": "true",
            "needs_extract": "",
            "return_to": "/search?q=Ami",
        },
        follow_redirects=False,
    )
    assert saved.status_code == 303
    assert saved.headers["location"] == (
        "/archive/entry?path=01_Collections%2FAmiga%2FAmigaVision"
        "&updated=1&return_to=%2Fsearch%3Fq%3DAmi"
    )
    updated = client.get(saved.headers["location"])
    assert updated.status_code == 200
    assert "Entry updated." in updated.text
    assert '<a href="/search?q=Ami">&larr; Back to results</a>' in updated.text

    unsafe = client.post(
        "/archive/edit",
        data={
            "path": path,
            "title": "AmigaVision 2024",
            "kind": "collection",
            "platform": "Amiga",
            "packaging": "folder",
            "return_to": "//evil.example/steal",
        },
        follow_redirects=False,
    )
    assert unsafe.status_code == 303
    assert "return_to" not in unsafe.headers["location"]
    fallback = client.get(unsafe.headers["location"])
    assert '<a href="/archive">&larr; Back to archive</a>' in fallback.text
    assert "evil.example" not in fallback.text
    assert sidecar.read_meta(cfg.archive_root / path)["custom_key"] == "keep me"


def test_list_edit_links_preserve_list_context(sample_client):
    client, _cfg, _fake = sample_client
    path = "01_Collections/Amiga/AmigaVision"
    archive = client.get("/archive", params={"group": "01_Collections"})
    assert (
        f'href="/archive/edit?path={path}'
        '&amp;return_to=/archive%3Fgroup%3D01_Collections%23archive-entries"'
        in archive.text
    )
    archive_edit = client.get(
        "/archive/edit",
        params={
            "path": path,
            "return_to": "/archive?group=01_Collections#archive-entries",
        },
    )
    assert (
        '<input type="hidden" name="return_to" '
        'value="/archive?group=01_Collections#archive-entries">'
        in archive_edit.text
    )
    assert (
        'href="/archive/entry?path=01_Collections%2FAmiga%2FAmigaVision'
        '&amp;return_to=%2Farchive%3Fgroup%3D01_Collections%23archive-entries"'
        in archive_edit.text
    )

    search = client.get("/search", params={"q": "Ami"})
    assert (
        f'href="/archive/edit?path={path}'
        '&amp;return_to=/search%3Fq%3DAmi"'
        in search.text
    )
    search_edit = client.get(
        "/archive/edit", params={"path": path, "return_to": "/search?q=Ami"}
    )
    assert (
        '<input type="hidden" name="return_to" value="/search?q=Ami">'
        in search_edit.text
    )


def test_archive_edit_platform_change_moves_entry(sample_client):
    client, cfg, _fake = sample_client
    path = "01_Collections/Amiga/AmigaVision"
    r = client.post(
        "/archive/edit",
        data={
            "path": path,
            "title": "AmigaVision 2024",
            "kind": "collection",
            "platform": "Atari ST",
            "packaging": "folder",
            "target_device": "",
            "tags": "amiga, aga",
            "notes": "AGA demo pack",
            "duplicate_of": "",
            "no_usb": "true",
            "needs_extract": "",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    new_path = "01_Collections/Atari ST/AmigaVision"
    assert r.headers["location"] == (
        f"/archive/entry?{urlencode({'path': new_path, 'updated': '1'})}"
    )
    assert not (cfg.archive_root / path).exists()
    assert (cfg.archive_root / new_path).is_dir()
    meta = sidecar.read_meta(cfg.archive_root / new_path)
    assert meta["platform"] == "Atari ST"
    page = client.get(r.headers["location"])
    assert page.status_code == 200
    assert "Entry updated." in page.text
    assert new_path in page.text
    assert "Atari ST" in page.text
    search = client.get("/search?q=AmigaVision&platform=Atari+ST")
    assert "1 result found." in search.text
    edit_page = client.get(f"/archive/edit?path={new_path}")
    assert 'name="platform" value="Atari ST"' in edit_page.text


def test_archive_edit_platform_conflict_keeps_entry(sample_client):
    client, cfg, _fake = sample_client
    path = "01_Collections/Amiga/AmigaVision"
    conflict = cfg.archive_root / "01_Collections" / "Atari ST" / "AmigaVision"
    conflict.mkdir(parents=True)
    (conflict / "meta.yaml").write_text("schema: 1\ntitle: Existing\n", encoding="utf-8")
    before = (cfg.archive_root / path / "meta.yaml").read_bytes()
    r = client.post(
        "/archive/edit",
        data={
            "path": path,
            "title": "AmigaVision 2024",
            "kind": "collection",
            "platform": "Atari ST",
            "packaging": "folder",
        },
        follow_redirects=False,
    )
    assert r.status_code == 400
    assert "target already exists" in r.text
    assert 'name="platform" value="Atari ST"' in r.text
    assert (cfg.archive_root / path / "meta.yaml").read_bytes() == before


def test_archive_edit_validation_error_keeps_meta(sample_client):
    client, cfg, _fake = sample_client
    path = "01_Collections/Amiga/AmigaVision"
    before = sidecar.read_meta(cfg.archive_root / path)
    r = client.post(
        "/archive/edit",
        data={
            "path": path,
            "title": "   ",
            "kind": "collection",
            "platform": "Amiga",
            "packaging": "folder",
        },
        follow_redirects=False,
    )
    assert r.status_code == 400
    assert "title must not be empty" in r.text
    assert 'class="flash error"' in r.text
    assert 'name="path" value="01_Collections/Amiga/AmigaVision"' in r.text
    assert sidecar.read_meta(cfg.archive_root / path)["title"] == before["title"]


def test_archive_edit_path_errors(sample_client):
    client, _cfg, _fake = sample_client
    invalid = client.get("/archive/edit?path=../escape")
    assert invalid.status_code == 400
    assert "invalid entry path" in invalid.text
    missing = client.get("/archive/edit?path=01_Collections/Amiga/Missing")
    assert missing.status_code == 404
    assert "entry folder not found" in missing.text
    file_path = client.get("/archive/edit?path=01_Collections/Amiga/AmigaVision/disk.hdf")
    assert file_path.status_code == 400
    assert "entry path is not a folder" in file_path.text


def test_archive_edit_escapes_html(sample_client):
    client, cfg, _fake = sample_client
    path = "01_Collections/Amiga/AmigaVision"
    r = client.post(
        "/archive/edit",
        data={
            "path": path,
            "title": "<script>alert(1)</script>",
            "kind": "collection",
            "platform": "Amiga",
            "packaging": "folder",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    archive = client.get(r.headers["location"])
    assert "<script>alert(1)</script>" not in archive.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in archive.text
    edit_page = client.get(f"/archive/edit?path={path}")
    assert "<script>alert(1)</script>" not in edit_page.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in edit_page.text
    assert sidecar.read_meta(cfg.archive_root / path)["title"] == "<script>alert(1)</script>"


def test_pages_show_pagination(sample_client):
    client, _cfg, _fake = sample_client
    with db.session_scope() as conn:
        for index in range(55):
            title = f"Bulk Item {index:02d}"
            cur = conn.execute(
                "INSERT INTO entries (path, folder_name, title, kind, platform) "
                "VALUES (?, ?, ?, 'other', 'Bulk')",
                (f"02_Games/Bulk/Item{index:02d}", f"Item{index:02d}", title),
            )
            conn.execute(
                "INSERT INTO entries_fts (rowid, title, platform, kind, folder_name) "
                "VALUES (?, ?, 'Bulk', 'other', ?)",
                (cur.lastrowid, title, f"Item{index:02d}"),
            )
    first = client.get("/partials/search?q=Bulk")
    assert "55 results found." in first.text
    assert "Showing 1&ndash;50 of 55." in first.text
    assert "offset=50" in first.text
    assert 'hx-get="/search?q=Bulk&amp;' in first.text
    assert 'hx-push-url="true"' in first.text
    assert "Previous" not in first.text
    second = client.get("/partials/search?q=Bulk&offset=50")
    assert "55 results found." in second.text
    assert "Showing 51&ndash;55 of 55." in second.text
    assert "<mark>Bulk</mark> Item 54" in second.text
    assert "Previous" in second.text
    assert "Next" not in second.text
    filtered = client.get("/partials/search?q=Bulk&no_guide=1")
    assert "Showing 1&ndash;50 of 55." in filtered.text
    assert "no_guide=1" in filtered.text


def test_usb_toggle_from_entry_page(sample_client):
    client, cfg, _fake = sample_client
    path = "01_Collections/Amiga/AmigaVision"
    page = client.get("/archive/entry", params={"path": path})
    assert page.status_code == 200
    assert 'action="/archive/usb"' in page.text
    assert "USB ✕" in page.text
    assert 'title="Include in USB mirror"' in page.text
    assert 'name="no_usb" value="false"' in page.text
    assert '<span class="badge no-usb-flag">No USB</span>' in page.text

    response = client.post(
        "/archive/usb",
        data={
            "path": path,
            "no_usb": "false",
            "origin": "entry",
            "return_to": "/search?q=Ami",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == (
        "/archive/entry?path=01_Collections%2FAmiga%2FAmigaVision"
        "&usb_saved=1&return_to=%2Fsearch%3Fq%3DAmi"
    )
    assert sidecar.read_meta(cfg.archive_root / path)["no_usb"] is False
    assert sidecar.read_meta(cfg.archive_root / path)["custom_key"] == "keep me"
    assert sidecar.read_meta(cfg.archive_root / path)["usb"] is False

    updated = client.get(response.headers["location"])
    assert updated.status_code == 200
    assert "USB mirror status updated." in updated.text
    assert "USB ✓" in updated.text
    assert 'title="Exclude from USB mirror"' in updated.text
    assert '<span class="badge no-usb-flag">No USB</span>' not in updated.text
    assert 'value="/search?q=Ami"' in updated.text

    excluded = client.post(
        "/archive/usb",
        data={"path": path, "no_usb": "true", "origin": "entry"},
        follow_redirects=False,
    )
    assert excluded.status_code == 303
    assert sidecar.read_meta(cfg.archive_root / path)["no_usb"] is True


def test_usb_toggle_htmx_in_archive_and_search(sample_client):
    client, cfg, _fake = sample_client
    archive = client.get("/archive")
    assert 'action="/archive/usb"' in archive.text
    assert "USB ✕" in archive.text
    assert "USB ✓" in archive.text
    assert 'hx-target="#archive-panel"' in archive.text

    response = client.post(
        "/archive/usb",
        data={
            "path": "01_Collections/Amiga/AmigaVision",
            "no_usb": "false",
            "origin": "archive",
            "return_to": "/archive?group=01_Collections#archive-entries",
        },
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200
    assert "<html" not in response.text
    assert 'id="archive-panel"' in response.text
    assert "USB ✓" in response.text
    assert '<span class="badge no-usb-flag">No USB</span>' not in response.text
    assert sidecar.read_meta(
        cfg.archive_root / "01_Collections/Amiga/AmigaVision"
    )["no_usb"] is False

    search = client.get("/search", params={"q": "MiSTer", "usb": "on"})
    assert search.status_code == 200
    assert "<mark>MiSTer</mark> Image Pack" in search.text
    assert "USB ✓" in search.text
    assert 'hx-target="#search-results"' in search.text
    excluded = client.post(
        "/archive/usb",
        data={
            "path": "11_Device_Images/MiSTer/ImagePack",
            "no_usb": "true",
            "origin": "search",
            "return_to": "/search?q=MiSTer&usb=on",
        },
        headers={"HX-Request": "true"},
    )
    assert excluded.status_code == 200
    assert "<html" not in excluded.text
    assert "MiSTer Image Pack" not in excluded.text
    assert "No entries match this search." in excluded.text
    assert sidecar.read_meta(
        cfg.archive_root / "11_Device_Images/MiSTer/ImagePack"
    )["no_usb"] is True


def test_usb_filters_all_on_off_in_archive_and_search(sample_client):
    client, _cfg, _fake = sample_client
    all_archive = client.get("/archive")
    on_archive = client.get("/archive", params={"usb": "on"})
    off_archive = client.get("/archive", params={"usb": "off"})
    assert "AmigaVision 2024" in all_archive.text and "ReDream" in all_archive.text
    assert "ReDream" in on_archive.text and "AmigaVision 2024" not in on_archive.text
    assert "AmigaVision 2024" in off_archive.text and "ReDream" not in off_archive.text
    assert (
        all_archive.text.index('id="archive-usb-filter"')
        < all_archive.text.index('id="archive-groups-heading"')
        < all_archive.text.index('id="archive-entries-heading"')
    )
    assert 'data-group="01_Collections"' in all_archive.text
    assert 'data-group="01_Collections"' not in on_archive.text
    assert 'data-group="02_Games"' in on_archive.text
    assert 'data-group="02_Games"' not in off_archive.text
    assert "3 entries indexed." in on_archive.text
    assert "1 entry indexed." in off_archive.text
    assert 'value="on" selected' in on_archive.text
    assert 'value="off" selected' in off_archive.text
    assert ">Included<" in on_archive.text and ">Excluded<" in on_archive.text
    assert 'id="archive-usb-filter"' in on_archive.text
    assert "usb=on" in on_archive.text
    assert 'name="usb"' in on_archive.text

    htmx_archive = client.get(
        "/archive", params={"usb": "on"}, headers={"HX-Request": "true"}
    )
    assert htmx_archive.status_code == 200
    assert "<html" not in htmx_archive.text
    assert 'id="archive-panel"' in htmx_archive.text
    assert "ReDream" in htmx_archive.text
    assert "AmigaVision 2024" not in htmx_archive.text

    all_search = client.get("/search")
    on_search = client.get("/search", params={"usb": "on"})
    off_search = client.get("/search", params={"usb": "off"})
    assert "AmigaVision 2024" in all_search.text and "ReDream" in all_search.text
    assert "ReDream" in on_search.text and "AmigaVision 2024" not in on_search.text
    assert "AmigaVision 2024" in off_search.text and "ReDream" not in off_search.text
    assert 'value="on" selected' in on_search.text
    assert 'value="off" selected' in off_search.text
    assert ">Included<" in on_search.text and ">Excluded<" in on_search.text
    assert "USB mirror" in on_search.text
    assert "usb=on" in on_search.text

    combined = client.get("/archive", params={"group": "01_Collections", "usb": "on"})
    assert "AmigaVision 2024" not in combined.text
    assert "No entries in this group with this USB filter." in combined.text


def test_quick_filters_active_chips_and_badges(sample_client):
    client, _cfg, _fake = sample_client
    amiga_path = "01_Collections/Amiga/AmigaVision"
    with db.session_scope() as conn:
        conn.execute("UPDATE entries SET has_guide = 1 WHERE path = ?", (amiga_path,))
        conn.execute(
            "UPDATE entries SET needs_extract = 1 "
            "WHERE path = '02_Games/Dreamcast/ReDream'"
        )
        conn.execute(
            "INSERT INTO entries (location, path, folder_name, title, kind, platform) "
            "VALUES ('local', '02_Games/Dreamcast/Conflict', 'Conflict', "
            "'Conflict Game', 'game', 'Dreamcast')"
        )
        conn.execute(
            "INSERT INTO entries (location, path, folder_name, title, kind, platform) "
            "VALUES ('cloud', '02_Games/Dreamcast/Conflict', 'Conflict', "
            "'Conflict Game', 'game', 'Dreamcast')"
        )

    search_no_guide = client.get("/search", params={"no_guide": "1"})
    assert "AmigaVision 2024" not in search_no_guide.text
    assert "ReDream" in search_no_guide.text
    assert "Conflict Game" in search_no_guide.text
    assert "<mark>" not in search_no_guide.text
    assert 'aria-label="Active filters"' not in search_no_guide.text
    assert 'aria-label="Remove No guide filter"' not in search_no_guide.text
    assert 'aria-pressed="true"' in search_no_guide.text
    assert 'name="no_guide" value="1"' in search_no_guide.text
    assert "return_to=/search%3Fno_guide%3D1" in search_no_guide.text

    search_needs = client.get("/search", params={"needs_extract": "1"})
    assert "ReDream" in search_needs.text
    assert "AmigaVision 2024" not in search_needs.text
    assert '<span class="badge needs-extract-flag">Needs extraction</span>' in search_needs.text

    search_conflict = client.get("/search", params={"conflict": "1"})
    assert "2 results found." in search_conflict.text
    assert search_conflict.text.count("Conflict Game") == 2
    assert "ReDream" not in search_conflict.text

    search_missing = client.get("/search", params={"missing_device": "1"})
    assert "MiSTer Image Pack" in search_missing.text
    assert "ReDream" not in search_missing.text
    assert (
        '<span class="badge missing-device-flag">No target device</span>'
        in search_missing.text
    )

    search_combo = client.get("/search", params={"platform": "Amiga", "no_guide": "1"})
    assert "No entries match this search." in search_combo.text
    assert 'aria-label="Active filters"' not in search_combo.text
    assert 'aria-label="Remove Platform filter"' not in search_combo.text
    assert 'aria-label="Remove No guide filter"' not in search_combo.text
    assert 'href="/search?platform=Amiga"' in search_combo.text

    archive_no_guide = client.get("/archive", params={"no_guide": "1"})
    assert "AmigaVision 2024" not in archive_no_guide.text
    assert 'name="no_guide" value="1"' in archive_no_guide.text
    assert 'aria-label="Active filters"' not in archive_no_guide.text
    assert 'aria-label="Remove No guide filter"' not in archive_no_guide.text
    assert 'aria-pressed="true"' in archive_no_guide.text
    assert 'data-group="01_Collections"' not in archive_no_guide.text
    assert 'data-group="02_Games"' in archive_no_guide.text
    assert 'data-group="11_Device_Images"' in archive_no_guide.text
    assert "return_to=/archive%3Fno_guide%3D1%23archive-entries" in archive_no_guide.text

    archive_combo = client.get("/archive", params={"usb": "on", "no_guide": "1"})
    assert 'aria-label="Remove USB mirror filter"' in archive_combo.text
    assert 'aria-label="Remove No guide filter"' not in archive_combo.text
    assert 'href="/archive?no_guide=1"' in archive_combo.text
    assert 'href="/archive?usb=on"' in archive_combo.text

    archive_group_platform = client.get(
        "/archive", params={"group": "01_Collections", "platform": "Amiga"}
    )
    assert _filter_chip_links(archive_group_platform.text) == [
        ("Remove Group filter", "/archive"),
        ("Remove Highlighted platform filter", "/archive?group=01_Collections"),
    ]


def test_over_15gb_quick_filter_in_search_and_archive(sample_client):
    client, _cfg, _fake = sample_client
    threshold = 15 * 1024**3
    with db.session_scope() as conn:
        conn.execute(
            "UPDATE entries SET size_bytes = ? WHERE title = 'AmigaVision 2024'",
            (threshold + 1,),
        )
        conn.execute(
            "UPDATE entries SET size_bytes = ? WHERE title = 'ReDream'",
            (threshold,),
        )
        conn.execute(
            "UPDATE entries SET size_bytes = ? WHERE title = 'MiSTer Image Pack'",
            (20 * 1024**3,),
        )

    search_page = client.get("/search", params={"over_15gb": "1"})
    assert "AmigaVision 2024" in search_page.text
    assert "MiSTer Image Pack" in search_page.text
    assert "ReDream" not in search_page.text
    assert "Over 15 GB" in search_page.text
    assert 'aria-pressed="true"' in search_page.text
    assert 'aria-label="Remove Over 15 GB filter"' not in search_page.text
    assert 'name="over_15gb" value="1"' in search_page.text
    assert "return_to=/search%3Fover_15gb%3D1" in search_page.text

    archive_page = client.get("/archive", params={"over_15gb": "1"})
    assert "AmigaVision 2024" in archive_page.text
    assert "MiSTer Image Pack" in archive_page.text
    assert "ReDream" not in archive_page.text
    assert 'aria-pressed="true"' in archive_page.text
    assert 'aria-label="Remove Over 15 GB filter"' not in archive_page.text
    assert 'name="over_15gb" value="1"' in archive_page.text
    assert "&amp;over_15gb=1" in archive_page.text
    assert "return_to=/archive%3Fover_15gb%3D1%23archive-entries" in archive_page.text
    assert 'data-group="02_Games"' not in archive_page.text
    assert 'data-group="01_Collections"' in archive_page.text


def test_usb_toggle_redirect_fallback_and_errors(sample_client):
    client, cfg, _fake = sample_client
    path = "02_Games/Dreamcast/ReDream"
    redirect = client.post(
        "/archive/usb",
        data={
            "path": path,
            "no_usb": "true",
            "origin": "archive",
            "return_to": "/archive?usb=off#archive-entries",
        },
        follow_redirects=False,
    )
    assert redirect.status_code == 303
    assert redirect.headers["location"] == "/archive?usb=off#archive-entries"
    assert sidecar.read_meta(cfg.archive_root / path)["no_usb"] is True

    included = client.post(
        "/archive/usb",
        data={
            "path": path,
            "no_usb": "false",
            "origin": "archive",
            "return_to": "https://evil.example/",
        },
        follow_redirects=False,
    )
    assert included.status_code == 303
    assert included.headers["location"].startswith("/archive/entry?path=")
    assert "https://evil.example" not in included.headers["location"]
    assert sidecar.read_meta(cfg.archive_root / path)["no_usb"] is False

    missing = client.post(
        "/archive/usb",
        data={"path": "01_Collections/Amiga/Missing", "no_usb": "true", "origin": "entry"},
    )
    assert missing.status_code == 404
    traversal = client.post(
        "/archive/usb",
        data={"path": "../escape", "no_usb": "true", "origin": "entry"},
    )
    assert traversal.status_code == 400


def test_usb_filter_is_preserved_in_pagination(sample_client):
    client, _cfg, _fake = sample_client
    with db.session_scope() as conn:
        conn.executemany(
            "INSERT INTO entries (path, folder_name, title, kind, platform, size_bytes, no_usb) "
            "VALUES (?, ?, ?, 'other', 'Platform', 1024, 0)",
            [
                (
                    f"99_Extra/Platform/Entry{index:02d}",
                    f"Entry{index:02d}",
                    f"Extra {index:02d}",
                )
                for index in range(51)
            ],
        )
    archive_first = client.get("/archive", params={"usb": "on"})
    assert archive_first.status_code == 200
    assert "54 entries indexed." in archive_first.text
    assert "offset=50" in archive_first.text and "usb=on" in archive_first.text
    archive_second = client.get("/archive", params={"usb": "on", "offset": 50})
    assert "usb=on" in archive_second.text
    assert "Previous" in archive_second.text

    search_first = client.get("/search", params={"usb": "on"})
    assert search_first.status_code == 200
    assert "54 results found." in search_first.text
    assert "&amp;usb=on" in search_first.text
    search_second = client.get("/search", params={"usb": "on", "offset": 50})
    assert "&amp;usb=on" in search_second.text
    assert "Previous" in search_second.text


def test_job_progress_bar_and_current_multi_url(sample_client):
    client, _cfg, _fake = sample_client
    queue = client.app.state.queue
    multi, _ = queue.enqueue(
        "https://example.org/a.zip",
        title="Multi",
        urls=[
            "https://example.org/a.zip",
            "https://example.org/b.zip",
            "https://example.org/c.zip",
        ],
    )
    waiting, _ = queue.enqueue("https://example.org/wait.zip", title="Waiting")
    items = [
        {
            "url": "https://example.org/a.zip",
            "gid": "g1",
            "status": "done",
            "total_bytes": 100,
            "completed_bytes": 100,
            "error": None,
            "files": ["Multi/a.zip"],
        },
        {
            "url": "https://example.org/b.zip",
            "gid": "g2",
            "status": "running",
            "total_bytes": 100,
            "completed_bytes": 50,
            "error": None,
            "files": [],
        },
        {
            "url": "https://example.org/c.zip",
            "gid": None,
            "status": "queued",
            "total_bytes": 0,
            "completed_bytes": 0,
            "error": None,
            "files": [],
        },
    ]
    with db.session_scope() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'running', gid = 'g2', total_bytes = 200, "
            "completed_bytes = 50, items = ? WHERE id = ?",
            (json.dumps(items), multi["id"]),
        )
        conn.execute(
            "UPDATE jobs SET status = 'running', gid = 'g3', total_bytes = 0, "
            "completed_bytes = 0 WHERE id = ?",
            (waiting["id"],),
        )

    page = client.get("/partials/jobs")
    assert page.status_code == 200
    assert '<progress class="job-progress" max="200" value="50"' in page.text
    assert "50 B / 200 B (25%)" in page.text
    assert "URL 2 of 3" in page.text
    assert "https://example.org/b.zip" in page.text
    assert "1 of 3 URLs done" in page.text
    assert '<progress class="job-progress" aria-label="Download progress"></progress>' in page.text
    assert "Waiting for download size" in page.text


def test_hide_finished_and_restore_jobs_ui(sample_client):
    client, cfg, _fake = sample_client
    queue = client.app.state.queue
    done, _ = queue.enqueue("https://example.org/done.zip", title="Done Job")
    pending, _ = queue.enqueue(
        "https://example.org/pending.zip",
        title="Pending Job",
        platform="Amiga",
        kind="collection",
        group="01_Collections",
    )
    failed, _ = queue.enqueue("https://example.org/failed.zip", title="Failed Job")
    cfg.inbound_dir.mkdir(parents=True, exist_ok=True)
    (cfg.inbound_dir / "done.zip").write_bytes(b"keep-done")
    with db.session_scope() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'done', files = '[\"done.zip\"]' WHERE id = ?",
            (done["id"],),
        )
        conn.execute(
            "UPDATE jobs SET status = 'done', category_status = 'pending' WHERE id = ?",
            (pending["id"],),
        )
        conn.execute(
            "UPDATE jobs SET status = 'failed', error = 'boom' WHERE id = ?",
            (failed["id"],),
        )

    page = client.get("/")
    assert "Hide finished" in page.text
    assert "Show hidden" in page.text
    heading = page.text.split('<div class="jobs-heading">', 1)[1].split('<div id="job-list"', 1)[0]
    assert heading.index('id="latest-downloads-heading"') < heading.index("Hide finished")
    assert heading.index("Hide finished") < heading.index("Show hidden")
    assert 'hx-get="/partials/jobs?show_hidden=1"' in page.text
    assert 'hx-push-url="/?show_hidden=1#downloads"' in page.text
    assert f'action="/jobs/{done["id"]}/hide"' in page.text
    assert "Pending Job" in page.text and "Failed Job" in page.text

    hidden = client.post(
        f"/jobs/{done['id']}/hide",
        data={"show_hidden": ""},
        headers={"HX-Request": "true"},
    )
    assert hidden.status_code == 200
    assert "Done Job" not in hidden.text
    assert "Pending Job" in hidden.text
    assert (cfg.inbound_dir / "done.zip").read_bytes() == b"keep-done"
    visible_ids = {job["id"] for job in queue.list_jobs()}
    assert done["id"] not in visible_ids

    shown_page = client.get("/?show_hidden=1")
    assert shown_page.status_code == 200
    assert "Done Job" in shown_page.text
    assert '<span class="badge job-hidden">hidden</span>' in shown_page.text
    assert "Restore" in shown_page.text
    assert "Back to visible jobs" in shown_page.text
    assert "Pending Job" not in shown_page.text and "Failed Job" not in shown_page.text
    assert 'hx-get="/partials/jobs/list?show_hidden=1"' in shown_page.text
    assert 'hx-get="/partials/jobs"' in shown_page.text
    assert 'hx-push-url="/#downloads"' in shown_page.text

    shown = client.get("/partials/jobs", params={"show_hidden": 1})
    assert shown.status_code == 200
    assert "Done Job" in shown.text
    assert "hidden" in shown.text
    assert "Restore" in shown.text
    assert "Back to visible jobs" in shown.text
    assert "Pending Job" not in shown.text and "Failed Job" not in shown.text
    heading = shown.text.split('<div class="jobs-heading">', 1)[1].split('<div id="job-list"', 1)[0]
    assert heading.index('id="latest-downloads-heading"') < heading.index("Back to visible jobs")

    shown_list = client.get("/partials/jobs/list", params={"show_hidden": 1})
    assert shown_list.status_code == 200
    assert "Done Job" in shown_list.text and "Restore" in shown_list.text
    assert "Pending Job" not in shown_list.text and "Failed Job" not in shown_list.text
    assert "Latest downloads" not in shown_list.text

    restored = client.post(
        f"/jobs/{done['id']}/unhide",
        data={"show_hidden": "1"},
        headers={"HX-Request": "true"},
    )
    assert restored.status_code == 200
    assert "Done Job" not in restored.text
    assert "Restore" not in restored.text
    assert "No hidden downloads." in restored.text
    assert "Done Job" in client.get("/").text

    cleared = client.post(
        "/jobs/hide-finished",
        data={"show_hidden": ""},
        headers={"HX-Request": "true"},
    )
    assert cleared.status_code == 200
    assert "Done Job" not in cleared.text
    assert "Pending Job" in cleared.text and "Failed Job" in cleared.text
    assert "Pending Job" in client.get("/").text
    assert "Done Job" in client.get("/partials/jobs", params={"show_hidden": 1}).text

    redirect = client.post(
        f"/jobs/{failed['id']}/hide", follow_redirects=False
    )
    assert redirect.status_code == 409
    fallback = client.post("/jobs/hide-finished", follow_redirects=False)
    assert fallback.status_code == 303
    assert fallback.headers["location"] == "/#downloads"
    hidden_view = client.post(
        "/jobs/hide-finished",
        data={"show_hidden": "1"},
        follow_redirects=False,
    )
    assert hidden_view.headers["location"] == "/?show_hidden=1#downloads"
