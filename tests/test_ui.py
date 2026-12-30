# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db, main
from app.config import Settings
from app.main import human_bytes

UI_ROOT = Path(__file__).resolve().parent.parent / "app"
TEMPLATES_DIR = UI_ROOT / "templates"
STATIC_DIR = UI_ROOT / "static"
VENDOR_DIR = STATIC_DIR / "vendor"
GERMAN_WORDS = (
    "der", "die", "das", "und", "nicht", "mit", "für", "oder",
    "werden", "wird", "sind", "ist", "archiv", "suche", "eingang",
)
UMLAUTS = set("äöüÄÖÜß")


def _ui_files() -> list[Path]:
    files = [*TEMPLATES_DIR.rglob("*"), *STATIC_DIR.rglob("*")]
    return sorted(
        p for p in files if p.is_file() and VENDOR_DIR not in p.parents
    )


def test_index_page(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "Retro Archive" in r.text
    assert '<html lang="en">' in r.text
    assert 'rel="icon"' in r.text and "/static/favicon.svg" in r.text
    header = r.text.split('<header class="top">', 1)[1].split("</header>", 1)[0]
    assert '<img class="brand-icon" src="/static/favicon.svg"' in header
    assert header.index("favicon.svg") < header.index("Retro Archive")
    assert header.index('<a href="/inbound">Inbound</a>') < header.index('<a href="/archive">Archive</a>')
    cards = r.text.split('<section class="cards">', 1)[1].split("</section>", 1)[0]
    assert cards.count('<a class="card card-link" href=') == 4
    assert '<a class="card card-link" href="/admin">' in cards
    assert "Inbox" in cards and "Archive" in cards and "Search" in cards and "Status" in cards
    positions = [cards.index(f">{title}<") for title in ("Inbox", "Archive", "Search", "Status")]
    assert positions == sorted(positions)
    assert "Open inbound" not in cards and "Browse the archive" not in cards
    assert "Version dev" in r.text
    assert 'href="/static/style.css?v=dev"' in r.text
    assert 'src="/static/vendor/htmx.min.js?v=dev"' in r.text
    assert 'src="/static/ui.js?v=dev"' in r.text
    assert '<div id="page-progress" class="page-progress" aria-hidden="true"></div>' in r.text
    assert r.headers["cache-control"] == "no-cache"
    assert "Downloads" in r.text
    assert "Latest downloads" in r.text
    assert 'id="downloads"' in r.text
    assert 'class="downloads-layout"' in r.text
    assert 'class="downloads-main"' in r.text
    assert 'class="jobs-panel"' in r.text
    layout = r.text.split('<div class="downloads-layout">', 1)[1].split("</section>", 1)[0]
    assert layout.index('<h2 id="downloads-heading">Downloads</h2>') < layout.index(
        'class="download-form"'
    )
    assert layout.index('class="download-form"') < layout.index(
        '<h2 id="latest-downloads-heading">Latest downloads</h2>'
    )
    assert layout.index('id="latest-downloads-heading"') < layout.index('id="job-list"')
    heading = layout.split('<div class="jobs-heading">', 1)[1].split('<div id="job-list"', 1)[0]
    assert heading.index('id="latest-downloads-heading"') < heading.index("Show hidden")
    assert "No downloads yet" in r.text
    assert "/static/vendor/htmx.min.js" in r.text
    assert 'hx-get="/partials/jobs/list"' in r.text
    assert 'hx-get="/partials/jobs?show_hidden=1"' in r.text
    assert 'hx-push-url="/?show_hidden=1#downloads"' in r.text
    assert 'hx-target="#jobs-panel"' in r.text
    assert 'hx-trigger="every 5s"' in r.text
    assert (
        '<div\n  id="job-list"\n  class="jobs-scroll"\n'
        '  hx-get="/partials/jobs/list"\n  hx-trigger="every 5s"\n'
        '  hx-swap="innerHTML"\n>'
        in r.text
    )
    assert "cdn.jsdelivr" not in r.text and "unpkg.com" not in r.text


def test_vendored_htmx_and_license_are_local(client):
    js = client.get("/static/vendor/htmx.min.js")
    assert js.status_code == 200
    assert "javascript" in js.headers["content-type"]
    assert "htmx" in js.text
    lic = client.get("/static/vendor/HTMX-LICENSE.txt")
    assert lic.status_code == 200
    assert "Zero-Clause BSD" in lic.text


def test_human_bytes_filter():
    assert human_bytes(0) == "0 B"
    assert human_bytes(1023) == "1023 B"
    assert human_bytes(1024) == "1.0 KB"
    assert human_bytes(5 * 1024**3) == "5.0 GB"
    assert human_bytes(1024**4) == "1.0 TB"
    assert human_bytes(None) == "0 B"
    assert human_bytes(-5) == "0 B"


def test_jobs_partial_renders_statuses_and_progress(client):
    queue = client.app.state.queue
    entries = [
        ("https://example.org/queued.zip", "Queued File", "queued", 0, 0, None),
        ("https://example.org/running.zip", "Running File", "running", 100, 40, None),
        ("https://example.org/done.zip", "Done File", "done", 100, 100, None),
        ("https://example.org/big.zip", "Big File", "done", 5 * 1024**3, 5 * 1024**3, None),
        (
            "https://example.org/failed.zip",
            "Failed File",
            "failed",
            100,
            40,
            "aria2 error 13: download aborted",
        ),
        ("https://example.org/cancelled.zip", "Cancelled File", "cancelled", 0, 0, "removed from aria2"),
        ("https://example.org/untitled.zip", "", "queued", 0, 0, None),
    ]
    for url, title, status, total, completed, error in entries:
        job, _ = queue.enqueue(url, title=title)
        with db.session_scope() as conn:
            conn.execute(
                "UPDATE jobs SET status = ?, total_bytes = ?, completed_bytes = ?, error = ?, "
                "started_at = ?, finished_at = ? WHERE id = ?",
                (status, total, completed, error, "2026-12-24T12:00:00Z", None, job["id"]),
            )
    r = client.get("/partials/jobs")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    for status in ("queued", "running", "done", "failed", "cancelled"):
        assert f'class="badge job-status {status}"' in r.text
    assert "Done File" in r.text
    assert "40 B / 100 B (40%)" in r.text
    assert "5.0 GB / 5.0 GB (100%)" in r.text
    assert "GB" in r.text
    assert "aria2 error 13: download aborted" in r.text
    assert "removed from aria2" in r.text
    assert "https://example.org/untitled.zip" in r.text
    assert "No downloads yet" not in r.text
    assert "added just now" in r.text
    assert 'action="/jobs/' in r.text and "/cancel\"" in r.text


def test_jobs_partial_renders_category_states(client):
    queue = client.app.state.queue
    pending, _ = queue.enqueue(
        "https://example.org/pending.zip",
        title="Pending Auto",
        platform="Amiga",
        kind="collection",
        group="01_Collections",
        target_device="Pi400",
    )
    categorizing, _ = queue.enqueue(
        "https://example.org/categorizing.zip",
        title="Categorizing",
        platform="Amiga",
        kind="collection",
        group="01_Collections",
    )
    done, _ = queue.enqueue(
        "https://example.org/categorized.zip",
        title="Categorized",
        platform="Amiga",
        kind="collection",
        group="01_Collections",
    )
    failed, _ = queue.enqueue(
        "https://example.org/category-failed.zip",
        title="Category Failed",
        platform="Amiga",
        kind="collection",
        group="01_Collections",
    )
    with db.session_scope() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'done' WHERE id = ?", (categorizing["id"],)
        )
        conn.execute(
            "UPDATE jobs SET status = 'done', category_status = 'done', "
            "category_path = '01_Collections/Amiga/categorized' WHERE id = ?",
            (done["id"],),
        )
        conn.execute(
            "UPDATE jobs SET status = 'done', category_status = 'failed', "
            "category_error = 'target already exists' WHERE id = ?",
            (failed["id"],),
        )
    r = client.get("/partials/jobs")
    assert r.status_code == 200
    assert "auto-categorize after download" in r.text
    assert "categorizing" in r.text
    assert "01_Collections / Amiga / collection / Pi400" in r.text
    assert "categorized" in r.text
    assert "01_Collections/Amiga/categorized" in r.text
    assert (
        'href="/archive/entry?path=01_Collections/Amiga/categorized"'
        in r.text
    )
    assert ">Open entry</a>" in r.text
    assert "added just now" in r.text
    assert "categorization failed" in r.text
    assert "target already exists" in r.text
    assert 'href="/inbound">Open inbound</a>' in r.text
    assert pending["id"] != categorizing["id"]


def test_job_actions_match_status(client):
    queue = client.app.state.queue
    ids: dict[str, int] = {}
    for status in ("queued", "running", "done", "failed", "cancelled"):
        job, _ = queue.enqueue(f"https://example.org/{status}.zip")
        with db.session_scope() as conn:
            conn.execute(
                "UPDATE jobs SET status = ? WHERE id = ?", (status, job["id"])
            )
        ids[status] = job["id"]
    r = client.get("/partials/jobs")
    for status in ("queued", "running"):
        assert f'action="/jobs/{ids[status]}/cancel"' in r.text
        assert f'hx-post="/jobs/{ids[status]}/cancel"' in r.text
    assert r.text.count("hx-confirm=") == 1
    assert "Cancel running download? Partial files remain in _inbound/." in r.text
    for status in ("done", "failed", "cancelled"):
        assert f"/jobs/{ids[status]}/cancel" not in r.text
    for status in ("failed", "cancelled"):
        assert f'action="/jobs/{ids[status]}/retry"' in r.text
        assert f'hx-post="/jobs/{ids[status]}/retry"' in r.text
        assert f'action="/jobs/{ids[status]}/dismiss"' in r.text
        assert f'hx-post="/jobs/{ids[status]}/dismiss"' in r.text
    for status in ("queued", "running", "done"):
        assert f"/jobs/{ids[status]}/retry" not in r.text
        assert f"/jobs/{ids[status]}/dismiss" not in r.text
    assert '<div class="job-actions">' in r.text
    assert r.text.count('hx-post=') == r.text.count('hx-disabled-elt="find button"')
    assert r.text.count('hx-post=') <= r.text.count('hx-indicator="#page-progress"')


def test_jobs_partial_shows_queue_positions_and_speed_eta(client):
    queue = client.app.state.queue
    first, _ = queue.enqueue("https://example.org/first.zip", title="First")
    second, _ = queue.enqueue("https://example.org/second.zip", title="Second")
    running, _ = queue.enqueue("https://example.org/run.zip", title="Running")
    with db.session_scope() as conn:
        items = json.dumps(
            [
                {
                    "url": "https://example.org/run.zip",
                    "gid": "gid-run",
                    "status": "running",
                    "total_bytes": 1000,
                    "completed_bytes": 200,
                    "download_speed": 100,
                    "error": None,
                    "files": [],
                }
            ]
        )
        conn.execute(
            "UPDATE jobs SET status = 'running', total_bytes = 1000, "
            "completed_bytes = 200, items = ? WHERE id = ?",
            (items, running["id"]),
        )
    page = client.get("/partials/jobs")
    assert page.status_code == 200
    assert "Queue position 1" in page.text
    assert "Queue position 2" in page.text
    assert "100 B/s" in page.text
    assert "ETA 8s" in page.text
    assert first["id"] != second["id"]

    index = client.get("/")
    assert index.status_code == 200
    assert "Queue position 1" in index.text
    assert "100 B/s" in index.text
    assert "ETA 8s" in index.text


def test_job_title_is_escaped(client):
    client.app.state.queue.enqueue("https://example.org/x.zip", title="<script>alert(1)</script>")
    r = client.get("/partials/jobs")
    assert "<script>alert(1)</script>" not in r.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in r.text


@pytest.mark.parametrize(
    ("path", "content_type"),
    [
        ("/static/style.css", "text/css"),
        ("/static/favicon.svg", "image/svg+xml"),
        ("/static/classification.js", "javascript"),
        ("/static/ui.js", "javascript"),
    ],
)
def test_static_assets(client, path, content_type):
    r = client.get(path)
    assert r.status_code == 200
    assert content_type in r.headers["content-type"]
    assert r.text.strip()


def test_missing_static_asset_is_404(client):
    assert client.get("/static/missing.css").status_code == 404


def test_sticky_header_and_theme_surface_styles(client):
    css = client.get("/static/style.css").text
    assert "position: sticky" in css
    assert "scroll-padding-top" in css
    assert "--header-bg:" in css
    assert "box-shadow: 0 2px 10px var(--header-shadow)" in css


def test_request_feedback_markup_script_and_styles(client):
    css = client.get("/static/style.css").text
    assert ".page-progress" in css
    assert ".page-progress.htmx-request" in css
    assert "transition-delay: 0.15s" in css
    assert "button:disabled" in css
    for desktop_css in css.split("@media (min-width: 1000px)")[1:]:
        assert ".search-form .search-actions" not in desktop_css.split("@media", 1)[0]
    js = client.get("/static/ui.js").text
    assert 'addEventListener("submit"' in js
    assert 'addEventListener("pageshow"' in js
    assert "aria-busy" in js
    assert 'event.key !== "/"' in js
    assert "syncSearchQuickFlags" in js
    assert '"over_15gb"' in js
    assert "data-confirm-trigger" in js
    assert "navigator.clipboard" in js
    assert "copyToClipboard" in js
    assert 'addEventListener("htmx:beforeSwap"' in js
    assert 'addEventListener("htmx:afterSwap"' in js
    assert "details.job-url-list[data-job-id]" in js
    assert "scrollTop" in js
    search = client.get("/search")
    assert '<form id="search-form" class="search-form" action="/search" method="get"' in search.text
    assert 'hx-indicator="#page-progress"' in search.text
    assert '<div id="search-results" hx-indicator="#page-progress">' in search.text
    assert "Press <kbd>/</kbd>" not in search.text
    assert "Search titles, platforms, kinds, tags, notes and folder names." not in search.text
    assert (
        search.text.index('class="search-actions"')
        < search.text.index('aria-label="Quick filters"')
        < search.text.index('id="search-results"')
    )
    assert search.text.count('aria-label="Quick filters"') == 1
    assert 'aria-label="Active filters"' not in search.text


def test_build_info_footer_admin_and_asset_version(tmp_path, clean_env, fake_aria2):
    commit = "4fc675a1234567890abcdef1234567890abcdef"
    cfg = Settings(
        archive_root=tmp_path / "archive",
        config_dir=tmp_path / "config",
        backup_dir=tmp_path / "backup",
        app_commit=commit,
        app_build_time="2026-12-26T21:39:34Z",
    )
    app = main.create_app(cfg, start_background=False, aria2=fake_aria2.client())
    with TestClient(app) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert page.headers["cache-control"] == "no-cache"
        assert 'href="/static/style.css?v=4fc675a"' in page.text
        assert 'src="/static/vendor/htmx.min.js?v=4fc675a"' in page.text
        assert 'src="/static/ui.js?v=4fc675a"' in page.text
        assert f'title="{commit}"' in page.text
        assert "Version 4fc675a" in page.text
        assert (
            'built <time datetime="2026-12-26T21:39:34Z">'
            "2026-12-26 22:39 CET</time>"
            in page.text
        )

        admin = client.get("/admin")
        assert "Version 4fc675a" in admin.text
        assert "2026-12-26 22:39 CET" in admin.text

        inbound = client.get("/inbound")
        assert 'src="/static/classification.js?v=4fc675a"' in inbound.text


def test_build_info_uses_configured_timezone(tmp_path, clean_env, fake_aria2):
    cfg = Settings(
        archive_root=tmp_path / "archive",
        config_dir=tmp_path / "config",
        backup_dir=tmp_path / "backup",
        tz="UTC",
        app_commit="4fc675a1234567890abcdef1234567890abcdef",
        app_build_time="2026-12-26T21:39:34Z",
    )
    app = main.create_app(cfg, start_background=False, aria2=fake_aria2.client())
    with TestClient(app) as client:
        page = client.get("/")
        assert (
            'built <time datetime="2026-12-26T21:39:34Z">'
            "2026-12-26 21:39 UTC</time>"
            in page.text
        )


def test_status_badge_ok(client):
    r = client.get("/")
    assert 'class="badge ok"' in r.text
    assert ">ok<" in r.text
    assert "degraded" not in r.text


def test_status_badge_degraded_when_archive_missing(client, cfg):
    shutil.rmtree(cfg.archive_root)
    r = client.get("/")
    assert r.status_code == 200
    assert 'class="badge degraded"' in r.text
    assert "archive folder missing" in r.text


def test_status_badge_degraded_when_archive_not_writable(client, monkeypatch):
    monkeypatch.setattr(Settings, "archive_writable", lambda self: False)
    r = client.get("/")
    assert r.status_code == 200
    assert 'class="badge degraded"' in r.text
    assert "archive folder not writable" in r.text


def test_status_badge_degraded_when_db_unavailable(client, monkeypatch):
    def broken_session_scope():
        raise RuntimeError("database down")

    monkeypatch.setattr(main, "session_scope", broken_session_scope)
    r = client.get("/")
    assert r.status_code == 200
    assert 'class="badge degraded"' in r.text
    assert "index database unavailable" in r.text


def test_ui_is_english():
    files = _ui_files()
    assert files
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert not (set(text) & UMLAUTS), f"umlaut in {path}"
        for word in GERMAN_WORDS:
            assert not re.search(rf"\b{re.escape(word)}\b", text, re.IGNORECASE), (
                f"German word {word!r} in {path}"
            )


def test_html_lang_attribute_is_english():
    base = (TEMPLATES_DIR / "base.html").read_text(encoding="utf-8")
    assert '<html lang="en">' in base


def test_no_location_reload():
    for path in _ui_files():
        assert "location.reload" not in path.read_text(encoding="utf-8"), path
