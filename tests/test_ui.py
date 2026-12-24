# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from app import main
from app.config import Settings

UI_ROOT = Path(__file__).resolve().parent.parent / "app"
TEMPLATES_DIR = UI_ROOT / "templates"
STATIC_DIR = UI_ROOT / "static"
GERMAN_WORDS = (
    "der", "die", "das", "und", "nicht", "mit", "für", "oder",
    "werden", "wird", "sind", "ist", "archiv", "suche", "eingang",
)
UMLAUTS = set("äöüÄÖÜß")


def _ui_files() -> list[Path]:
    files = [*TEMPLATES_DIR.rglob("*"), *STATIC_DIR.rglob("*")]
    return sorted(p for p in files if p.is_file())


def test_index_page(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "Retro Archive" in r.text
    assert '<html lang="en">' in r.text
    assert 'rel="icon"' in r.text and "/static/favicon.svg" in r.text


@pytest.mark.parametrize(
    ("path", "content_type"),
    [("/static/style.css", "text/css"), ("/static/favicon.svg", "image/svg+xml")],
)
def test_static_assets(client, path, content_type):
    r = client.get(path)
    assert r.status_code == 200
    assert content_type in r.headers["content-type"]
    assert r.text.strip()


def test_missing_static_asset_is_404(client):
    assert client.get("/static/missing.css").status_code == 404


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
