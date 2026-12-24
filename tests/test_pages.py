# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app import db, sidecar
from app.config import Settings
from app.main import create_app


@pytest.fixture
def sample_client(sample_archive, tmp_path, clean_env, fake_aria2):
    cfg = Settings(archive_root=sample_archive, config_dir=tmp_path / "ui-config")
    app = create_app(cfg, start_background=False, aria2=fake_aria2.client())
    with TestClient(app) as client:
        yield client, cfg, fake_aria2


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
    assert '<div id="inbound-panel">' in r.text
    assert 'hx-post="/inbound/categorize"' in r.text
    assert 'hx-target="#inbound-panel"' in r.text
    assert 'name="item" value="lone.zip"' in r.text
    assert 'list="platform-options"' in r.text
    assert 'name="kind"' in r.text and 'name="group"' in r.text
    assert 'value="collection"' in r.text and 'value="01_Collections"' in r.text
    assert 'value="metadata"' in r.text and 'value="07_Metadata"' in r.text
    assert 'hx-get="/partials/inbound"' in r.text
    assert "/static/vendor/htmx.min.js" in r.text


def test_inbound_partial_returns_fragment(sample_client):
    client, _cfg, _fake = sample_client
    r = client.get("/partials/inbound")
    assert r.status_code == 200
    assert '<div id="inbound-panel">' in r.text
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
        },
    )
    assert r.status_code == 200
    assert 'class="flash error"' in r.text
    assert "target already exists" in r.text
    assert 'name="item" value="lone.zip"' in r.text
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
        },
    )
    assert r.status_code == 200
    assert "platform contains invalid characters" in r.text
    assert (cfg.inbound_dir / "lone.zip").is_file()


def test_search_page_and_filters(sample_client):
    client, _cfg, _fake = sample_client
    r = client.get("/search")
    assert r.status_code == 200
    assert '<html lang="en">' in r.text
    assert "4 results found." in r.text
    for title in ("AmigaVision 2024", "DOSBox Staging", "MiSTer Image Pack", "ReDream"):
        assert title in r.text
    assert 'hx-get="/partials/search"' in r.text
    assert 'hx-target="#search-results"' in r.text
    assert 'hx-trigger="input changed delay:300ms, search"' in r.text
    assert 'name="platform"' in r.text and 'value="Amiga"' in r.text
    assert 'name="kind"' in r.text and 'value="collection"' in r.text

    q = client.get("/search?q=Ami")
    assert "1 result found." in q.text and "AmigaVision 2024" in q.text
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
    assert "1 result found." in r.text and "MiSTer Image Pack" in r.text
    assert "<html" not in r.text
    game = client.get("/partials/search?kind=game")
    assert "ReDream" in game.text and "AmigaVision 2024" not in game.text
    empty = client.get("/partials/search?q=zzz")
    assert "No entries match this search." in empty.text


def test_search_empty_index_uses_archive_empty_state(client):
    r = client.get("/search")
    assert r.status_code == 200
    assert "No entries indexed yet." in r.text


def test_pages_escape_html(sample_archive, tmp_path, clean_env, fake_aria2):
    xss_entry = sample_archive / "02_Games" / "Dreamcast" / "XssEntry"
    xss_entry.mkdir()
    (xss_entry / "meta.yaml").write_text(
        "schema: 1\ntitle: '<script>alert(\"x\")</script>'\nkind: game\nplatform: Dreamcast\n",
        encoding="utf-8",
    )
    inbound_name = "<img src=x onerror=alert(1)>.zip"
    (sample_archive / "_inbound" / inbound_name).write_bytes(b"x")
    cfg = Settings(archive_root=sample_archive, config_dir=tmp_path / "xss-config")
    app = create_app(cfg, start_background=False, aria2=fake_aria2.client())
    with TestClient(app) as client:
        search = client.get("/search?q=alert")
        assert "<script>alert" not in search.text
        assert "&lt;script&gt;alert(&#34;x&#34;)&lt;/script&gt;" in search.text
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
    assert '<div id="archive-panel">' in r.text
    assert 'hx-post="/archive/rescan"' in r.text
    assert 'hx-target="#archive-panel"' in r.text
    assert "01_Collections / Amiga" in r.text
    assert "1 entry" in r.text and "117.7 MB" in r.text
    assert "02_Games / Dreamcast" in r.text
    assert "11_Device_Images / MiSTer" in r.text
    assert "81_Misc_Emulators / DOS_WIN" in r.text
    for text in (
        "AmigaVision 2024",
        "01_Collections/Amiga/AmigaVision",
        "ReDream",
        "MiSTer Image Pack",
        "DOSBox Staging",
    ):
        assert text in r.text
    home = client.get("/")
    assert '<a href="/archive">Archive</a>' in home.text
    assert '<a href="/archive">Browse the archive</a>' in home.text


def test_archive_partial_returns_fragment(sample_client):
    client, _cfg, _fake = sample_client
    r = client.get("/partials/archive")
    assert r.status_code == 200
    assert '<div id="archive-panel">' in r.text
    assert "<html" not in r.text
    assert "4 entries indexed." in r.text
    assert "AmigaVision 2024" in r.text
    assert 'hx-post="/archive/rescan"' in r.text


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
    assert "99_Extra / Platform" in first.text
    assert "51 entries" in first.text and "51.0 KB" in first.text
    assert "offset=50" in first.text and ">Next<" in first.text
    assert ">Previous<" not in first.text
    second = client.get("/partials/archive?offset=50")
    assert "55 entries indexed." in second.text
    assert "Extra 50" in second.text
    assert ">Previous<" in second.text
    assert ">Next<" not in second.text
    empty = client.get("/partials/archive?offset=100")
    assert "55 entries indexed." in empty.text
    assert "No entries on this page." in empty.text


def test_archive_rescan_runs_in_background_and_updates_counters(
    sample_client, sample_archive
):
    client, _cfg, _fake = sample_client
    initial = client.get("/archive")
    assert "4 entries indexed." in initial.text
    assert "New After Rescan" not in initial.text

    folder = sample_archive / "01_Collections" / "Amiga" / "NewEntry"
    folder.mkdir()
    (folder / "meta.yaml").write_text(
        "schema: 1\ntitle: \"New After Rescan\"\nkind: tool\nplatform: Amiga\n"
        "size_bytes: 2048\n",
        encoding="utf-8",
    )
    stale = client.get("/partials/archive")
    assert "4 entries indexed." in stale.text
    assert "New After Rescan" not in stale.text

    started = client.post("/archive/rescan")
    assert started.status_code == 200
    assert "Rescan started." in started.text
    assert 'hx-get="/partials/archive?offset=0"' in started.text
    assert 'hx-trigger="load delay:500ms"' in started.text

    updated = started
    for _ in range(100):
        updated = client.get("/partials/archive")
        if "Rescan finished: 5 entries indexed." in updated.text:
            break
        time.sleep(0.01)
    assert "Rescan finished: 5 entries indexed." in updated.text
    assert "5 entries indexed." in updated.text
    assert "New After Rescan" in updated.text
    assert "2 entries" in updated.text
    assert 'class="flash success"' in updated.text


def test_archive_rescan_failure_reports_message(sample_client, monkeypatch):
    client, _cfg, _fake = sample_client

    def fail_rebuild(archive_root):
        raise RuntimeError("boom")

    monkeypatch.setattr("app.scanner.rebuild_index", fail_rebuild)
    started = client.post("/archive/rescan")
    assert started.status_code == 200
    assert "Rescan started." in started.text
    updated = started
    for _ in range(100):
        updated = client.get("/partials/archive")
        if "Rescan failed" in updated.text:
            break
        time.sleep(0.01)
    assert "Rescan failed; see logs." in updated.text
    assert 'class="flash error"' in updated.text
    assert 'hx-trigger="load delay:500ms"' not in updated.text


def test_archive_rescan_missing_root_keeps_index(sample_client, tmp_path):
    client, cfg, _fake = sample_client
    initial = client.get("/archive")
    assert "4 entries indexed." in initial.text

    cfg.archive_root = tmp_path / "missing-archive"
    started = client.post("/archive/rescan")
    assert started.status_code == 200
    assert "Rescan started." in started.text
    updated = started
    for _ in range(100):
        updated = client.get("/partials/archive")
        if "Rescan failed" in updated.text:
            break
        time.sleep(0.01)
    assert "Rescan failed: archive root not available, index kept." in updated.text
    assert "0 entries indexed" not in updated.text
    assert 'class="flash error"' in updated.text
    assert "4 entries indexed." in updated.text
    assert "AmigaVision 2024" in updated.text
    assert 'hx-trigger="load delay:500ms"' not in updated.text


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
    assert "offset=50" in first.text
    assert "Previous" not in first.text
    second = client.get("/partials/search?q=Bulk&offset=50")
    assert "55 results found." in second.text
    assert "Bulk Item 54" in second.text
    assert "Previous" in second.text
    assert "Next" not in second.text
