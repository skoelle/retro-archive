# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import asyncio
import os
import threading
from pathlib import Path

import pytest

from app import contents

META = """schema: 1
title: "Media Demo"
kind: collection
platform: Amiga
"""


def _entry(root: Path, relative: str = "01_Collections/Amiga/MediaDemo") -> Path:
    folder = root / relative
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "meta.yaml").write_text(META, encoding="utf-8")
    return folder


def _populate(folder: Path) -> None:
    (folder / "track.mp3").write_bytes(b"0123456789")
    (folder / "clip.mkv").write_bytes(b"matroska")
    (folder / "readme.txt").write_text("notes", encoding="utf-8")
    disc = folder / "Disc"
    disc.mkdir()
    (disc / "nested.ogg").write_bytes(b"OggS")
    (folder / "@eaDir").mkdir()
    (folder / "@eaDir" / "ignored.mp3").write_bytes(b"ignored")
    (folder / "#recycle").mkdir()
    (folder / "#recycle" / "old.mp3").write_bytes(b"old")
    (folder / ".DS_Store").write_bytes(b"metadata")


def test_list_folder_filters_sorts_and_paginates(tmp_path):
    root = tmp_path / "archive"
    folder = _entry(root)
    _populate(folder)
    outside = tmp_path / "outside.mp3"
    outside.write_bytes(b"outside")
    (folder / "linked.mp3").symlink_to(outside)
    outside_dir = tmp_path / "outside-dir"
    outside_dir.mkdir()
    (folder / "linked-dir").symlink_to(outside_dir, target_is_directory=True)

    result = contents.list_folder(root, "01_Collections/Amiga/MediaDemo")
    assert result["folder_name"] == "MediaDemo"
    assert result["subdir"] == ""
    assert result["breadcrumbs"] == []
    assert result["total"] == 4
    assert [item["name"] for item in result["items"]] == [
        "Disc",
        "clip.mkv",
        "readme.txt",
        "track.mp3",
    ]
    by_name = {item["name"]: item for item in result["items"]}
    assert by_name["Disc"]["is_dir"] is True
    assert by_name["track.mp3"]["media_kind"] == "audio"
    assert by_name["track.mp3"]["media_type"] == "audio/mpeg"
    assert by_name["track.mp3"]["size_bytes"] == 10
    assert by_name["clip.mkv"]["media_kind"] == "video"
    assert by_name["clip.mkv"]["media_type"] == "video/x-matroska"
    assert by_name["readme.txt"]["media_kind"] == ""
    for hidden in ("meta.yaml", ".DS_Store", "@eaDir", "#recycle"):
        assert hidden not in by_name

    page = contents.list_folder(
        root, "01_Collections/Amiga/MediaDemo", limit=2, offset=2
    )
    assert page["total"] == 4
    assert page["limit"] == 2 and page["offset"] == 2
    assert [item["name"] for item in page["items"]] == ["readme.txt", "track.mp3"]

    nested = contents.list_folder(
        root, "01_Collections/Amiga/MediaDemo", subdir="Disc"
    )
    assert nested["subdir"] == "Disc"
    assert nested["breadcrumbs"] == [{"name": "Disc", "path": "Disc"}]
    assert [item["relative_path"] for item in nested["items"]] == ["Disc/nested.ogg"]
    assert nested["items"][0]["media_type"] == "audio/ogg"


def test_list_folder_shows_leading_underscore_and_dot_names(tmp_path):
    root = tmp_path / "archive"
    folder = _entry(root)
    soundtrack = folder / "_Soundtrack"
    soundtrack.mkdir()
    (soundtrack / "_bonus.mp3").write_bytes(b"bonus")
    hidden_dir = folder / "_hidden"
    hidden_dir.mkdir()
    (hidden_dir / "secret.mp3").write_bytes(b"secret")
    (folder / ".dotfile").write_text("visible", encoding="utf-8")
    (folder / "#snapshot").mkdir()
    (folder / "#snapshot" / "note.txt").write_text("visible", encoding="utf-8")
    (folder / "@eaDir").mkdir()
    (folder / "#recycle").mkdir()
    (folder / ".DS_Store").write_bytes(b"metadata")
    outside = tmp_path / "outside.mp3"
    outside.write_bytes(b"outside")
    (folder / "linked.mp3").symlink_to(outside)

    result = contents.list_folder(root, "01_Collections/Amiga/MediaDemo")
    names = [item["name"] for item in result["items"]]
    assert names == ["#snapshot", "_hidden", "_Soundtrack", ".dotfile"]
    assert "_Soundtrack" in names and "_hidden" in names
    for hidden in ("meta.yaml", ".DS_Store", "@eaDir", "#recycle", "linked.mp3"):
        assert hidden not in names

    nested = contents.list_folder(
        root, "01_Collections/Amiga/MediaDemo", subdir="_Soundtrack"
    )
    assert nested["subdir"] == "_Soundtrack"
    assert nested["breadcrumbs"] == [{"name": "_Soundtrack", "path": "_Soundtrack"}]
    assert nested["items"][0]["name"] == "_bonus.mp3"
    assert nested["items"][0]["relative_path"] == "_Soundtrack/_bonus.mp3"
    assert nested["items"][0]["media_kind"] == "audio"

    for relative in ("_Soundtrack/_bonus.mp3", "_hidden/secret.mp3", ".dotfile"):
        if relative.endswith(".mp3"):
            path, mime, kind, resolved = contents.resolve_media_file(
                root, "01_Collections/Amiga/MediaDemo", relative
            )
            assert path == folder / relative
            assert mime == "audio/mpeg" and kind == "audio" and resolved == relative

    for hidden in (
        ".DS_Store",
        "meta.yaml",
        "@eaDir/ignored.mp3",
        "#recycle/old.mp3",
    ):
        with pytest.raises(contents.ContentsValidationError):
            contents.resolve_media_file(root, "01_Collections/Amiga/MediaDemo", hidden)


def test_list_folder_rejects_unsafe_and_missing_paths(tmp_path):
    root = tmp_path / "archive"
    folder = _entry(root)
    (folder / "Disc").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (folder / "linked").symlink_to(outside, target_is_directory=True)
    with pytest.raises(contents.ContentsValidationError):
        contents.list_folder(root, "01_Collections/Amiga/MediaDemo", subdir="../Disc")
    with pytest.raises(contents.ContentsValidationError):
        contents.list_folder(root, "01_Collections/Amiga/MediaDemo", subdir="linked")
    with pytest.raises(contents.ContentsNotFound):
        contents.list_folder(root, "01_Collections/Amiga/MediaDemo", subdir="Missing")
    with pytest.raises(contents.ContentsNotFound):
        contents.list_folder(root, "01_Collections/Amiga/Missing")
    with pytest.raises(contents.ContentsValidationError):
        contents.list_folder(root, "01_Collections/Amiga/_HiddenEntry")


def test_resolve_media_file_allows_only_safe_media(tmp_path):
    root = tmp_path / "archive"
    folder = _entry(root)
    _populate(folder)
    outside = tmp_path / "outside.mp3"
    outside.write_bytes(b"outside")
    (folder / "linked.mp3").symlink_to(outside)
    (folder / "_hidden.mp3").write_bytes(b"hidden")

    path, mime, kind, relative = contents.resolve_media_file(
        root, "01_Collections/Amiga/MediaDemo", "track.mp3"
    )
    assert path == folder / "track.mp3"
    assert mime == "audio/mpeg" and kind == "audio" and relative == "track.mp3"
    _, mime, kind, relative = contents.resolve_media_file(
        root, "01_Collections/Amiga/MediaDemo", "Disc/nested.ogg"
    )
    assert mime == "audio/ogg" and kind == "audio" and relative == "Disc/nested.ogg"
    _, mime, kind, relative = contents.resolve_media_file(
        root, "01_Collections/Amiga/MediaDemo", "_hidden.mp3"
    )
    assert mime == "audio/mpeg" and kind == "audio" and relative == "_hidden.mp3"

    with pytest.raises(contents.ContentsUnsupported):
        contents.resolve_media_file(root, "01_Collections/Amiga/MediaDemo", "readme.txt")
    with pytest.raises(contents.ContentsValidationError):
        contents.resolve_media_file(root, "01_Collections/Amiga/MediaDemo", "../meta.yaml")
    with pytest.raises(contents.ContentsValidationError):
        contents.resolve_media_file(root, "01_Collections/Amiga/MediaDemo", "linked.mp3")
    for hidden in ("@eaDir/ignored.mp3", "#recycle/old.mp3", ".DS_Store"):
        with pytest.raises(contents.ContentsValidationError):
            contents.resolve_media_file(
                root, "01_Collections/Amiga/MediaDemo", hidden
            )
    with pytest.raises(contents.ContentsNotFound):
        contents.resolve_media_file(root, "01_Collections/Amiga/MediaDemo", "missing.mp3")
    with pytest.raises(contents.ContentsNotFound):
        contents.resolve_media_file(root, "01_Collections/Amiga/MediaDemo", "Disc")


def test_entry_detail_lists_contents_and_plays_media(client, cfg):
    rel = "01_Collections/Amiga/MediaDemo"
    folder = _entry(cfg.archive_root, rel)
    _populate(folder)
    (folder / "linked.mp3").symlink_to(folder / "track.mp3")

    page = client.get("/archive/entry", params={"path": rel})
    assert page.status_code == 200
    assert "Contents" in page.text
    for name in ("Disc", "track.mp3", "clip.mkv", "readme.txt"):
        assert name in page.text
    assert "meta.yaml" not in page.text
    assert "@eaDir" not in page.text
    assert "linked.mp3" not in page.text

    nested = client.get("/archive/entry", params={"path": rel, "subdir": "Disc"})
    assert nested.status_code == 200
    assert "nested.ogg" in nested.text
    assert "subdir=Disc" in nested.text
    assert "breadcrumb" in nested.text

    audio = client.get("/archive/entry", params={"path": rel, "file": "track.mp3"})
    assert audio.status_code == 200
    assert "<audio controls" in audio.text
    assert "file=track.mp3" in audio.text
    assert "media-panel" in audio.text

    video = client.get("/archive/entry", params={"path": rel, "file": "clip.mkv"})
    assert video.status_code == 200
    assert "<video controls" in video.text
    assert "file=clip.mkv" in video.text
    assert "Video playback depends" in video.text

    unsafe = client.get("/archive/entry", params={"path": rel, "subdir": "../escape"})
    assert unsafe.status_code == 200
    assert "invalid folder path" in unsafe.text

    unsupported = client.get("/archive/entry", params={"path": rel, "file": "readme.txt"})
    assert unsupported.status_code == 200
    assert "unsupported media type" in unsupported.text


def test_entry_detail_browses_and_plays_hidden_prefixed_soundtrack(client, cfg):
    rel = "01_Collections/Amiga/MediaDemo"
    folder = _entry(cfg.archive_root, rel)
    soundtrack = folder / "_Soundtrack"
    soundtrack.mkdir()
    (soundtrack / "_bonus.mp3").write_bytes(b"bonus-audio")

    page = client.get("/archive/entry", params={"path": rel})
    assert page.status_code == 200
    assert "_Soundtrack" in page.text
    assert "meta.yaml" not in page.text

    nested = client.get(
        "/archive/entry", params={"path": rel, "subdir": "_Soundtrack"}
    )
    assert nested.status_code == 200
    assert "_bonus.mp3" in nested.text

    player = client.get(
        "/archive/entry",
        params={"path": rel, "file": "_Soundtrack/_bonus.mp3"},
    )
    assert player.status_code == 200
    assert "<audio controls" in player.text
    assert "file=_Soundtrack/_bonus.mp3" in player.text

    audio = client.get(
        "/archive/file",
        params={"path": rel, "file": "_Soundtrack/_bonus.mp3"},
    )
    assert audio.status_code == 200
    assert audio.content == b"bonus-audio"
    assert audio.headers["content-type"] == "audio/mpeg"
    assert audio.headers["content-disposition"].startswith("inline;")


def test_archive_media_file_streams_inline_media_and_ranges(client, cfg):
    rel = "01_Collections/Amiga/MediaDemo"
    folder = _entry(cfg.archive_root, rel)
    _populate(folder)
    outside = cfg.archive_root.parent / "outside.mp3"
    outside.write_bytes(b"outside")
    (folder / "linked.mp3").symlink_to(outside)
    (folder / "_hidden").mkdir()
    (folder / "_hidden" / "secret.mp3").write_bytes(b"secret-audio")
    audio_bytes = (folder / "track.mp3").read_bytes()

    audio = client.get("/archive/file", params={"path": rel, "file": "track.mp3"})
    assert audio.status_code == 200
    assert audio.content == audio_bytes
    assert audio.headers["content-type"] == "audio/mpeg"
    assert audio.headers["content-disposition"].startswith("inline;")
    assert audio.headers["x-content-type-options"] == "nosniff"
    assert audio.headers["accept-ranges"] == "bytes"
    assert audio.headers["cache-control"] == "private, max-age=3600"

    partial = client.get(
        "/archive/file",
        params={"path": rel, "file": "track.mp3"},
        headers={"Range": "bytes=2-5"},
    )
    assert partial.status_code == 206
    assert partial.content == audio_bytes[2:6]
    assert partial.headers["content-range"] == "bytes 2-5/10"

    head = client.head("/archive/file", params={"path": rel, "file": "track.mp3"})
    assert head.status_code == 200
    assert head.headers["content-length"] == "10"

    video = client.get("/archive/file", params={"path": rel, "file": "clip.mkv"})
    assert video.status_code == 200
    assert video.headers["content-type"] == "video/x-matroska"

    nested = client.get(
        "/archive/file", params={"path": rel, "file": "Disc/nested.ogg"}
    )
    assert nested.status_code == 200
    assert nested.headers["content-type"] == "audio/ogg"

    assert (
        client.get("/archive/file", params={"path": rel, "file": "readme.txt"}).status_code
        == 415
    )
    assert (
        client.get("/archive/file", params={"path": rel, "file": "../meta.yaml"}).status_code
        == 400
    )
    assert (
        client.get("/archive/file", params={"path": rel, "file": "linked.mp3"}).status_code
        == 400
    )
    hidden_prefix = client.get(
        "/archive/file", params={"path": rel, "file": "_hidden/secret.mp3"}
    )
    assert hidden_prefix.status_code == 200
    assert hidden_prefix.content == b"secret-audio"
    assert (
        client.get(
            "/archive/file", params={"path": rel, "file": "@eaDir/ignored.mp3"}
        ).status_code
        == 400
    )
    assert (
        client.get(
            "/archive/file", params={"path": rel, "file": "#recycle/old.mp3"}
        ).status_code
        == 400
    )
    assert (
        client.get("/archive/file", params={"path": rel, "file": "missing.mp3"}).status_code
        == 404
    )
    assert (
        client.get("/archive/file", params={"path": rel, "file": "Disc"}).status_code == 404
    )
    assert (
        client.get(
            "/archive/file", params={"path": "01_Collections/Amiga/Missing", "file": "a.mp3"}
        ).status_code
        == 404
    )


def test_list_folder_stats_only_requested_page(tmp_path, monkeypatch):
    root = tmp_path / "archive"
    folder = _entry(root)
    for index in range(10):
        (folder / f"file{index:02d}.zip").write_bytes(b"x")
    original = Path.lstat
    seen: list[str] = []

    def counted_lstat(self: Path, *args, **kwargs):
        if self.parent == folder:
            seen.append(self.name)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", counted_lstat)
    result = contents.list_folder(
        root, "01_Collections/Amiga/MediaDemo", limit=2, offset=3
    )
    assert [item["name"] for item in result["items"]] == ["file03.zip", "file04.zip"]
    assert result["total"] == 10
    assert sorted(seen) == ["file03.zip", "file04.zip"]


def test_folder_contents_cache_reuses_scan_and_invalidates(tmp_path, monkeypatch):
    root = tmp_path / "archive"
    folder = _entry(root)
    (folder / "a.zip").write_bytes(b"a")
    (folder / "b.zip").write_bytes(b"b")
    calls: list[Path] = []
    original = contents._scan_entries

    def counted(path: Path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(contents, "_scan_entries", counted)
    cache = contents.FolderContentsCache(scan_timeout=1.0)

    async def scenario():
        try:
            first = await cache.list_folder(root, "01_Collections/Amiga/MediaDemo", limit=1)
            second = await cache.list_folder(root, "01_Collections/Amiga/MediaDemo", limit=2)
            assert [i["name"] for i in first["items"]] == ["a.zip"]
            assert [i["name"] for i in second["items"]] == ["a.zip", "b.zip"]
            assert len(calls) == 1
            (folder / "c.zip").write_bytes(b"c")
            future = folder.stat().st_mtime + 10
            os.utime(folder, (future, future))
            third = await cache.list_folder(root, "01_Collections/Amiga/MediaDemo")
            assert [i["name"] for i in third["items"]] == ["a.zip", "b.zip", "c.zip"]
            assert len(calls) == 2
        finally:
            await cache.aclose()

    asyncio.run(scenario())


def test_folder_contents_cache_returns_pending_for_slow_scan(tmp_path, monkeypatch):
    root = tmp_path / "archive"
    folder = _entry(root)
    (folder / "track.mp3").write_bytes(b"audio")
    release = threading.Event()
    calls = 0
    original = contents._scan_entries

    def slow_scan(path: Path):
        nonlocal calls
        calls += 1
        release.wait(timeout=2.0)
        return original(path)

    monkeypatch.setattr(contents, "_scan_entries", slow_scan)
    cache = contents.FolderContentsCache(scan_timeout=0.01)

    async def scenario():
        try:
            with pytest.raises(contents.ContentsPending, match="being prepared"):
                await cache.list_folder(root, "01_Collections/Amiga/MediaDemo")
            with pytest.raises(contents.ContentsPending, match="being prepared"):
                await cache.list_folder(root, "01_Collections/Amiga/MediaDemo")
            release.set()
            for _ in range(100):
                await asyncio.sleep(0.01)
                try:
                    result = await cache.list_folder(root, "01_Collections/Amiga/MediaDemo")
                except contents.ContentsPending:
                    continue
                break
            else:
                raise AssertionError("background scan did not finish")
            assert [item["name"] for item in result["items"]] == ["track.mp3"]
            assert calls == 1
        finally:
            release.set()
            await cache.aclose()

    asyncio.run(scenario())


def test_entry_page_shows_pending_then_cached_contents(client, cfg, monkeypatch):
    rel = "01_Collections/Amiga/MediaDemo"
    folder = _entry(cfg.archive_root, rel)
    (folder / "track.mp3").write_bytes(b"audio")
    release = threading.Event()
    original = contents._scan_entries

    def slow_scan(path: Path):
        release.wait(timeout=2.0)
        return original(path)

    monkeypatch.setattr(contents, "_scan_entries", slow_scan)
    client.app.state.contents_cache = contents.FolderContentsCache(scan_timeout=0.01)
    page = client.get("/archive/entry", params={"path": rel})
    assert page.status_code == 200
    assert "Contents listing is being prepared" in page.text
    assert 'role="status"' in page.text
    release.set()
    for _ in range(100):
        page = client.get("/archive/entry", params={"path": rel})
        if "track.mp3" in page.text:
            break
        assert "Contents listing is being prepared" in page.text
    assert "track.mp3" in page.text and "1 item in this folder" in page.text


def test_list_folder_filters_and_sorts_names_without_rescanning(tmp_path):
    root = tmp_path / "archive"
    folder = _entry(root)
    for name in ("Alpha.zip", "beta.txt", "Gamma.adf", "delta.track"):
        (folder / name).write_bytes(b"x")
    (folder / "TrackFolder").mkdir()
    (folder / "AnotherFolder").mkdir()
    result = contents.list_folder(root, "01_Collections/Amiga/MediaDemo", q=" track ")
    assert result["q"] == "track"
    assert result["sort"] == "name"
    assert result["folder_total"] == 6
    assert result["total"] == 2
    assert [item["name"] for item in result["items"]] == [
        "TrackFolder",
        "delta.track",
    ]

    descending = contents.list_folder(
        root, "01_Collections/Amiga/MediaDemo", sort="name_desc"
    )
    assert descending["sort"] == "name_desc"
    assert [item["name"] for item in descending["items"]] == [
        "TrackFolder",
        "AnotherFolder",
        "Gamma.adf",
        "delta.track",
        "beta.txt",
        "Alpha.zip",
    ]
    assert [item["name"] for item in descending["items"][:2]] == [
        "TrackFolder",
        "AnotherFolder",
    ]

    filtered_desc = contents.list_folder(
        root, "01_Collections/Amiga/MediaDemo", q="A", sort="name_desc"
    )
    assert [item["name"] for item in filtered_desc["items"]] == [
        "TrackFolder",
        "AnotherFolder",
        "Gamma.adf",
        "delta.track",
        "beta.txt",
        "Alpha.zip",
    ]

    fallback = contents.list_folder(
        root, "01_Collections/Amiga/MediaDemo", q="missing", sort="size"
    )
    assert fallback["sort"] == "name"
    assert fallback["total"] == 0 and fallback["folder_total"] == 6
    assert fallback["items"] == []

    long_query = contents.list_folder(
        root, "01_Collections/Amiga/MediaDemo", q="x" * 250
    )
    assert len(long_query["q"]) == contents.CONTENTS_QUERY_MAX_LENGTH


def test_folder_cache_reuses_scan_for_filters_and_sorts(tmp_path, monkeypatch):
    root = tmp_path / "archive"
    folder = _entry(root)
    (folder / "alpha.zip").write_bytes(b"a")
    (folder / "beta.zip").write_bytes(b"b")
    calls: list[Path] = []
    original = contents._scan_entries

    def counted(path: Path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(contents, "_scan_entries", counted)
    cache = contents.FolderContentsCache(scan_timeout=1.0)

    async def scenario():
        try:
            first = await cache.list_folder(
                root, "01_Collections/Amiga/MediaDemo", q="alpha"
            )
            second = await cache.list_folder(
                root, "01_Collections/Amiga/MediaDemo", sort="name_desc"
            )
            assert [item["name"] for item in first["items"]] == ["alpha.zip"]
            assert [item["name"] for item in second["items"]] == [
                "beta.zip",
                "alpha.zip",
            ]
            assert len(calls) == 1
        finally:
            await cache.aclose()

    asyncio.run(scenario())


def test_resolve_file_allows_regular_files_and_rejects_hidden(tmp_path):
    root = tmp_path / "archive"
    folder = _entry(root)
    _populate(folder)
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    (folder / "linked.txt").symlink_to(outside)

    path, mime, kind, relative = contents.resolve_file(
        root, "01_Collections/Amiga/MediaDemo", "readme.txt"
    )
    assert path == folder / "readme.txt"
    assert mime == "" and kind == "" and relative == "readme.txt"
    _, mime, kind, _ = contents.resolve_file(
        root, "01_Collections/Amiga/MediaDemo", "track.mp3"
    )
    assert mime == "audio/mpeg" and kind == "audio"

    with pytest.raises(contents.ContentsValidationError):
        contents.resolve_file(root, "01_Collections/Amiga/MediaDemo", "../meta.yaml")
    with pytest.raises(contents.ContentsValidationError):
        contents.resolve_file(root, "01_Collections/Amiga/MediaDemo", "linked.txt")
    with pytest.raises(contents.ContentsValidationError):
        contents.resolve_file(root, "01_Collections/Amiga/MediaDemo", "meta.yaml")
    with pytest.raises(contents.ContentsValidationError):
        contents.resolve_file(root, "01_Collections/Amiga/MediaDemo", "@eaDir/ignored.mp3")
    with pytest.raises(contents.ContentsNotFound):
        contents.resolve_file(root, "01_Collections/Amiga/MediaDemo", "missing.txt")
    with pytest.raises(contents.ContentsNotFound):
        contents.resolve_file(root, "01_Collections/Amiga/MediaDemo", "Disc")


def test_archive_download_serves_any_safe_file_as_attachment(client, cfg):
    rel = "01_Collections/Amiga/MediaDemo"
    folder = _entry(cfg.archive_root, rel)
    _populate(folder)
    outside = cfg.archive_root.parent / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    (folder / "linked.txt").symlink_to(outside)

    download = client.get(
        "/archive/download", params={"path": rel, "file": "readme.txt"}
    )
    assert download.status_code == 200
    assert download.content == b"notes"
    assert download.headers["content-type"] == "application/octet-stream"
    assert download.headers["content-disposition"].startswith("attachment;")
    assert download.headers["x-content-type-options"] == "nosniff"
    assert download.headers["cache-control"] == "private, max-age=3600"

    head = client.head(
        "/archive/download", params={"path": rel, "file": "readme.txt"}
    )
    assert head.status_code == 200

    nested = client.get(
        "/archive/download", params={"path": rel, "file": "Disc/nested.ogg"}
    )
    assert nested.status_code == 200
    assert nested.content == b"OggS"

    assert (
        client.get(
            "/archive/download", params={"path": rel, "file": "../meta.yaml"}
        ).status_code
        == 400
    )
    assert (
        client.get(
            "/archive/download", params={"path": rel, "file": "linked.txt"}
        ).status_code
        == 400
    )
    assert (
        client.get(
            "/archive/download", params={"path": rel, "file": "@eaDir/ignored.mp3"}
        ).status_code
        == 400
    )
    assert (
        client.get(
            "/archive/download", params={"path": rel, "file": "missing.txt"}
        ).status_code
        == 404
    )
    assert (
        client.get(
            "/archive/download", params={"path": rel, "file": "Disc"}
        ).status_code
        == 404
    )


def test_entry_contents_filter_sort_toolbar_and_partial(client, cfg):
    rel = "01_Collections/Amiga/MediaDemo"
    folder = _entry(cfg.archive_root, rel)
    _populate(folder)

    page = client.get(
        "/archive/entry",
        params={
            "path": rel,
            "contents_q": "track",
            "contents_sort": "name_desc",
            "return_to": "/search?q=media",
        },
    )
    assert page.status_code == 200
    assert "Filter this folder" in page.text
    assert "track.mp3" in page.text
    assert "readme.txt" not in page.text
    assert 'value="name_desc" selected' in page.text
    assert "Clear" in page.text
    assert "/archive/download?path=01_Collections/Amiga/MediaDemo&amp;file=track.mp3" in page.text

    partial = client.get(
        "/partials/archive/contents",
        params={
            "path": rel,
            "contents_q": "track",
            "contents_sort": "name_desc",
            "return_to": "/search?q=media",
        },
    )
    assert partial.status_code == 200
    assert "track.mp3" in partial.text
    assert "readme.txt" not in partial.text
    assert "<html" not in partial.text
    replace_url = partial.headers["hx-replace-url"]
    assert replace_url.startswith("/archive/entry?path=")
    assert "contents_q=track" in replace_url
    assert "contents_sort=name_desc" in replace_url
    assert "return_to=" in replace_url

    pushed = client.get(
        "/partials/archive/contents",
        params={"path": rel, "contents_offset": 1, "history": "push"},
    )
    assert pushed.status_code == 200
    assert "contents_offset=1" in pushed.headers["hx-push-url"]

    empty = client.get(
        "/partials/archive/contents", params={"path": rel, "contents_q": "missing"}
    )
    assert empty.status_code == 200
    assert "No files or folders match" in empty.text
    assert "0 of 4 items" in empty.text


def test_entry_contents_pager_keeps_filter_and_sort(client, cfg):
    rel = "01_Collections/Amiga/MediaDemo"
    folder = _entry(cfg.archive_root, rel)
    for index in range(105):
        (folder / f"demo-{index:03d}.adf").write_bytes(b"x")
    (folder / "other.txt").write_bytes(b"x")

    page = client.get(
        "/archive/entry",
        params={"path": rel, "contents_q": "demo", "contents_sort": "name_desc"},
    )
    assert page.status_code == 200
    assert "105 of 106 items" in page.text
    assert "contents_offset=100" in page.text
    assert "contents_q=demo" in page.text
    assert "contents_sort=name_desc" in page.text
    assert "history=push" in page.text
    assert page.text.count('hx-indicator="#page-progress"') >= 2
