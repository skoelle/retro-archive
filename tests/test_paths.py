# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import pytest

from app.paths import is_ignored, safe_child, sanitize_name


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
