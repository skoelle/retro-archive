# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import pytest
import yaml

from app.sidecar import SidecarError, meta_path, read_meta, update_meta


def test_read_meta_missing_returns_none(tmp_path):
    assert read_meta(tmp_path) is None


def test_update_meta_creates_file(tmp_path):
    folder = tmp_path / "entry"
    folder.mkdir()
    result = update_meta(folder, {"schema": 1, "title": "Amiga Ä", "tags": ["aga"]})
    assert result["title"] == "Amiga Ä"
    assert meta_path(folder).is_file()
    assert read_meta(folder) == {"schema": 1, "title": "Amiga Ä", "tags": ["aga"]}
    assert "Ä" in meta_path(folder).read_text(encoding="utf-8")


def test_update_meta_preserves_unknown_keys(tmp_path):
    folder = tmp_path / "entry"
    folder.mkdir()
    meta_path(folder).write_text(
        "schema: 1\ncustom_key: keep me\nnested:\n  a: 1\ntitle: Old\n",
        encoding="utf-8",
    )
    update_meta(folder, {"title": "New", "notes": "changed"})
    data = read_meta(folder)
    assert data == {
        "schema": 1,
        "custom_key": "keep me",
        "nested": {"a": 1},
        "title": "New",
        "notes": "changed",
    }


def test_invalid_yaml_is_not_overwritten(tmp_path):
    folder = tmp_path / "entry"
    folder.mkdir()
    original = "title: [broken\n"
    meta_path(folder).write_text(original, encoding="utf-8")
    with pytest.raises(SidecarError):
        read_meta(folder)
    with pytest.raises(SidecarError):
        update_meta(folder, {"title": "New"})
    assert meta_path(folder).read_text(encoding="utf-8") == original
    assert sorted(p.name for p in folder.iterdir()) == ["meta.yaml"]


@pytest.mark.parametrize("content", ["- a\n- b\n", "1: value\n", "text\n"])
def test_read_meta_rejects_non_mapping(tmp_path, content):
    folder = tmp_path / "entry"
    folder.mkdir()
    meta_path(folder).write_text(content, encoding="utf-8")
    with pytest.raises(SidecarError):
        read_meta(folder)


def test_update_meta_rejects_missing_folder(tmp_path):
    with pytest.raises(SidecarError):
        update_meta(tmp_path / "missing", {"title": "x"})


def test_empty_meta_is_empty_mapping(tmp_path):
    folder = tmp_path / "entry"
    folder.mkdir()
    meta_path(folder).write_text("", encoding="utf-8")
    assert read_meta(folder) == {}


def test_update_meta_writes_valid_yaml_with_unknown_types(tmp_path):
    folder = tmp_path / "entry"
    folder.mkdir()
    update_meta(folder, {"title": "T", "tags": ["a", "b"], "size_bytes": 42, "usb": False})
    raw = yaml.safe_load(meta_path(folder).read_text(encoding="utf-8"))
    assert raw["tags"] == ["a", "b"]
    assert raw["usb"] is False
    assert list(raw.keys()) == ["title", "tags", "size_bytes", "usb"]
