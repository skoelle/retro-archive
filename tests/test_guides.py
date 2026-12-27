# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from app import db, guides, scanner, sidecar
from app.config import Settings

ENTRY = "11_Device_Images/Pi400/Pi4000"
URL = "https://guides.example/guides/getting-started/"
FETCH_URL = "https://guides.example/guides/getting-started/"

@pytest.fixture(autouse=True)
def allow_test_host(monkeypatch):
    async def allow(host, port):
        return None

    monkeypatch.setattr(guides, "_resolve_public_host", allow)


PAGE = """<!doctype html>
<html>
<head><title>Getting started</title></head>
<body>
<a class="sl-skip-link" href="#main">Skip to content</a>
<header><nav>Main navigation</nav></header>
<main>
  <h1>Getting started</h1>
  <p>From the SD card image to a running system.</p>
  <h2 id="what">What you need <a href="#what"><span class="sr-only">Section titled</span><svg></svg></a></h2>
  <ul>
    <li>A supported board</li>
    <li>A microSD card</li>
  </ul>
  <div class="aside">
    <p>Do not switch off until the welcome window appears.</p>
  </div>
  <ol>
    <li>Download <code>Pi4000.img.xz</code>.</li>
    <li>Write it to the card.</li>
  </ol>
  <table>
    <thead><tr><th>Your file</th><th>Goes into</th></tr></thead>
    <tbody>
      <tr><td>Kickstart ROMs</td><td><code>amiga/rom</code></td></tr>
      <tr><td>Floppies</td><td><code>amiga/adf</code></td></tr>
    </tbody>
  </table>
  <script>alert("ignore me")</script>
</main>
<footer>Footer text</footer>
</body>
</html>
"""


def _archive(tmp_path: Path) -> tuple[Settings, Path]:
    root = tmp_path / "archive"
    folder = root / ENTRY
    folder.mkdir(parents=True)
    (folder / "meta.yaml").write_text(
        "schema: 1\n"
        'title: "Pi4000"\nkind: device_image\nplatform: Pi400\n'
        "target_device: Pi400\nnotes: keep\ncustom_key: keep me\n",
        encoding="utf-8",
    )
    (folder / "image.img").write_bytes(b"image")
    cfg = Settings(archive_root=root, config_dir=tmp_path / "config")
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(root) == 1
    return cfg, folder


def _mock(text: str = PAGE, *, status: int = 200, headers: dict[str, str] | None = None):
    def handle(request: httpx.Request) -> httpx.Response:
        response_headers = {"content-type": "text/html; charset=utf-8"}
        if headers:
            response_headers.update(headers)
        return httpx.Response(status, text=text, headers=response_headers)

    return httpx.MockTransport(handle)


def test_extract_text_prefers_main_and_keeps_structure():
    text = guides.extract_text_from_html(PAGE)
    assert text.startswith("# Getting started")
    assert "From the SD card image to a running system." in text
    assert "## What you need" in text
    assert "Section titled" not in text
    assert "- A supported board\n- A microSD card" in text
    assert "Do not switch off until the welcome window appears." in text
    assert "1. Download Pi4000.img.xz.\n2. Write it to the card." in text
    assert "Your file | Goes into" in text
    assert "Kickstart ROMs | amiga/rom" in text
    assert "Main navigation" not in text
    assert "Footer text" not in text
    assert "ignore me" not in text


def test_extract_text_prefers_article_over_main():
    html = (
        "<main><p>Main text</p><article><h1>Article</h1><p>Body text</p></article></main>"
    )
    text = guides.extract_text_from_html(html)
    assert "Body text" in text and "Main text" not in text


def test_fetch_guide_text_html_and_redirect():
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/start":
            return httpx.Response(302, headers={"location": "/guides/getting-started/"})
        return httpx.Response(
            200, text=PAGE, headers={"content-type": "text/html; charset=utf-8"}
        )

    transport = httpx.MockTransport(handle)
    text = asyncio.run(
        guides.fetch_guide_text("https://guides.example/start", transport=transport)
    )
    assert "# Getting started" in text
    assert calls == [
        "https://guides.example/start",
        "https://guides.example/guides/getting-started/",
    ]


def test_fetch_guide_text_plain_text():
    transport = _mock("  Line one\r\n\r\n\r\nLine two  ", headers={"content-type": "text/plain"})
    text = asyncio.run(guides.fetch_guide_text(FETCH_URL, transport=transport))
    assert text == "Line one\n\nLine two"


@pytest.mark.parametrize(
    "url",
    [
        "",
        "ftp://guides.example/guide",
        "file:///etc/passwd",
        "http://localhost/guide",
        "http://127.0.0.1/guide",
        "http://10.0.0.5/guide",
        "http://169.254.169.254/latest/meta-data/",
        "https://user:pass@guides.example/guide",
        "https://guides.example/a b",
    ],
)
def test_invalid_guide_urls_are_rejected(url):
    with pytest.raises(guides.GuideValidationError):
        guides.normalize_guide_url(url)


@pytest.mark.parametrize(
    ("text", "headers", "status"),
    [
        ("no html", {"content-type": "application/json"}, 200),
        ("<html><body></body></html>", {"content-type": "text/html"}, 200),
        ("server error", {"content-type": "text/html"}, 500),
    ],
)
def test_fetch_guide_text_errors(text, headers, status):
    transport = _mock(text, status=status, headers=headers)
    with pytest.raises(guides.GuideFetchError):
        asyncio.run(guides.fetch_guide_text(FETCH_URL, transport=transport))


def test_fetch_guide_text_response_size_limit():
    transport = _mock(
        "x" * (guides.MAX_RESPONSE_BYTES + 10),
        headers={"content-type": "text/plain"},
    )
    with pytest.raises(guides.GuideFetchError, match="too large"):
        asyncio.run(guides.fetch_guide_text(FETCH_URL, transport=transport))


def test_save_guide_preserves_files_and_updates_index(tmp_path):
    _cfg, folder = _archive(tmp_path)
    result = guides.save_guide(
        tmp_path / "archive", ENTRY, URL, "First paragraph.\n\nSecond paragraph."
    )
    assert result["available"] is True
    assert result["file"] == "GETTING_STARTED.txt"
    assert (folder / "GETTING_STARTED.txt").read_text(encoding="utf-8") == (
        "First paragraph.\n\nSecond paragraph."
    )
    meta = sidecar.read_meta(folder)
    assert meta["custom_key"] == "keep me"
    assert meta["notes"] == "keep"
    assert meta["getting_started"]["url"] == URL
    assert meta["getting_started"]["file"] == "GETTING_STARTED.txt"
    assert meta["getting_started"]["added"].endswith("Z")
    with db.session_scope() as conn:
        row = conn.execute(
            "SELECT has_guide FROM entries WHERE path = ?", (ENTRY,)
        ).fetchone()
    assert row["has_guide"] == 1

    second = guides.save_guide(tmp_path / "archive", ENTRY, URL, "Replacement text.")
    assert second["file"] == "GETTING_STARTED-2.txt"
    assert (folder / "GETTING_STARTED.txt").read_text(encoding="utf-8").startswith(
        "First paragraph."
    )
    assert (folder / "GETTING_STARTED-2.txt").read_text(encoding="utf-8") == (
        "Replacement text."
    )
    assert sidecar.read_meta(folder)["getting_started"]["file"] == "GETTING_STARTED-2.txt"
    loaded = guides.load_guide(tmp_path / "archive", ENTRY)
    assert loaded["available"] is True and loaded["text"] == "Replacement text."
    assert loaded["versions"] == 2


def test_save_guide_never_overwrites_existing_file(tmp_path):
    _cfg, folder = _archive(tmp_path)
    existing = folder / "GETTING_STARTED.txt"
    existing.write_text("user file", encoding="utf-8")
    result = guides.save_guide(tmp_path / "archive", ENTRY, URL, "New guide")
    assert result["file"] == "GETTING_STARTED-2.txt"
    assert existing.read_text(encoding="utf-8") == "user file"
    assert result["available"] is True


def test_save_guide_validation_does_not_create_files(tmp_path):
    _cfg, folder = _archive(tmp_path)
    before_files = sorted(path.name for path in folder.iterdir())
    before_meta = (folder / "meta.yaml").read_bytes()
    with pytest.raises(guides.GuideValidationError):
        guides.save_guide(tmp_path / "archive", ENTRY, URL, "   ")
    with pytest.raises(guides.GuideValidationError):
        guides.save_guide(tmp_path / "archive", ENTRY, "ftp://example.org/x", "text")
    with pytest.raises(guides.GuideValidationError):
        guides.save_guide(tmp_path / "archive", ENTRY, URL, "bad\x00text")
    assert sorted(path.name for path in folder.iterdir()) == before_files
    assert (folder / "meta.yaml").read_bytes() == before_meta


def test_load_guide_handles_url_only_and_symlinks(tmp_path):
    _cfg, folder = _archive(tmp_path)
    sidecar.update_meta(
        folder,
        {"getting_started": {"url": URL, "file": None, "added": "2026-12-25T12:00:00Z"}},
    )
    loaded = guides.load_guide(tmp_path / "archive", ENTRY)
    assert loaded["url"] == URL and loaded["available"] is False
    assert guides.has_guide(folder) is False

    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    (folder / "GETTING_STARTED.txt").symlink_to(outside)
    sidecar.update_meta(
        folder,
        {"getting_started": {"url": URL, "file": "GETTING_STARTED.txt", "added": "x"}},
    )
    loaded = guides.load_guide(tmp_path / "archive", ENTRY)
    assert loaded["available"] is False
    assert guides.has_guide(folder) is False


def test_fetch_and_store_quiet_keeps_failure_non_fatal(tmp_path):
    _cfg, folder = _archive(tmp_path)
    transport = _mock("broken", status=503, headers={"content-type": "text/html"})
    stored = asyncio.run(
        guides.fetch_and_store_quiet(
            tmp_path / "archive", ENTRY, URL, transport=transport
        )
    )
    assert stored is False
    assert not (folder / "GETTING_STARTED.txt").exists()
    assert "getting_started" not in sidecar.read_meta(folder)


def test_fetch_and_store_writes_text_and_keeps_source_url(tmp_path):
    _cfg, folder = _archive(tmp_path)
    stored = asyncio.run(
        guides.fetch_and_store(
            tmp_path / "archive", ENTRY, URL, transport=_mock()
        )
    )
    assert stored["available"] is True
    assert (folder / "GETTING_STARTED.txt").read_text(encoding="utf-8").startswith(
        "# Getting started"
    )
    assert sidecar.read_meta(folder)["getting_started"]["url"] == URL
