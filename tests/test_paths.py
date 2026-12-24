# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

from pathlib import Path

import pytest

from app.paths import is_ignored, relative_inbound_path, safe_child, sanitize_name


@pytest.mark.parametrize(
    ("name", "ignored"),
    [
        ("_inbound", True),
        ("_workbench", True),
        ("@eaDir", True),
        (".hidden", True),
        ("#recycle", True),
        ("", True),
        ("01_Collections", False),
        ("Amiga", False),
    ],
)
def test_is_ignored(name, ignored):
    assert is_ignored(name) is ignored


def test_safe_child_joins_relative(tmp_path):
    assert safe_child(tmp_path, "01_Collections/Amiga/AmigaVision") == (
        tmp_path / "01_Collections" / "Amiga" / "AmigaVision"
    )


@pytest.mark.parametrize(
    "relative",
    ["", "../etc/passwd", "/etc/passwd", "a/../../b", "a\\b", "_inbound/x", "@eaDir/x", "a/\x00b"],
)
def test_safe_child_rejects_bad_paths(tmp_path, relative):
    with pytest.raises(ValueError):
        safe_child(tmp_path, relative)


def test_relative_inbound_path_accepts_safe_paths(tmp_path):
    inbound = tmp_path / "archive" / "_inbound"
    assert relative_inbound_path(inbound, str(inbound), str(inbound / "file.zip")) == "file.zip"
    assert relative_inbound_path(inbound, "", "sub/file.zip") == "sub/file.zip"
    assert (
        relative_inbound_path(inbound, "/aria2/inbound", "/aria2/inbound/x/y.7z")
        == "x/y.7z"
    )
    assert (
        relative_inbound_path(inbound, str(inbound), str(inbound / "_name.zip"))
        == "_name.zip"
    )
    assert relative_inbound_path(inbound, str(inbound), str(inbound / ".hidden.7z")) == ".hidden.7z"
    assert (
        relative_inbound_path(inbound, str(inbound), str(inbound / "sub" / "_x.bin"))
        == "sub/_x.bin"
    )


@pytest.mark.parametrize(
    "file_path",
    [
        "",
        "/etc/passwd",
        "../escape.zip",
        "../x",
        "a/../../b",
        "sub/../../escape.zip",
        "a\\b.zip",
        "a\x00b.zip",
        str(Path("/other/inbound/../escape.zip")),
    ],
)
def test_relative_inbound_path_rejects_unsafe(tmp_path, file_path):
    inbound = tmp_path / "archive" / "_inbound"
    with pytest.raises(ValueError):
        relative_inbound_path(inbound, "/other/inbound", file_path)


def test_sanitize_name_cleans():
    assert sanitize_name('Amiga: "Vision" 2024?') == "Amiga Vision 2024"
    assert sanitize_name("  ..Gamebase..  ") == "Gamebase"
    assert sanitize_name("a/b\\c") == "a b c"


def test_sanitize_name_truncates_bytes():
    name = sanitize_name("ä" * 200)
    assert len(name.encode("utf-8")) <= 150
    assert name


@pytest.mark.parametrize("bad", ["", "   ", "..", "\x00"])
def test_sanitize_name_rejects_empty(bad):
    with pytest.raises(ValueError):
        sanitize_name(bad)
