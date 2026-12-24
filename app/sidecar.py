# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Read and write meta.yaml files next to archive entries."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

import yaml

META_NAME = "meta.yaml"


class SidecarError(RuntimeError):
    """meta.yaml is missing, invalid or could not be written."""


def meta_path(folder: Path) -> Path:
    return folder / META_NAME


def read_meta(folder: Path) -> dict[str, Any] | None:
    """Return the parsed meta.yaml mapping, or None when the file is missing."""
    path = meta_path(folder)
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file():
        raise SidecarError("meta.yaml is not a regular file")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SidecarError(f"could not read meta.yaml: {exc}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise SidecarError(f"invalid meta.yaml: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict) or not all(isinstance(key, str) for key in data):
        raise SidecarError("meta.yaml must be a mapping with string keys")
    return data


def update_meta(folder: Path, fields: dict[str, Any]) -> dict[str, Any]:
    """Merge fields into meta.yaml, preserving unknown keys, and write atomically."""
    if not folder.is_dir():
        raise SidecarError("entry folder does not exist")
    existing = read_meta(folder) or {}
    merged = {**existing, **fields}
    try:
        text = yaml.safe_dump(
            merged,
            sort_keys=False,
            allow_unicode=True,
            default_flow_style=False,
        )
    except yaml.YAMLError as exc:
        raise SidecarError(f"could not serialize meta.yaml: {exc}") from exc
    tmp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=folder,
            prefix=".meta.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_name = handle.name
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, meta_path(folder))
        tmp_name = None
    except OSError as exc:
        raise SidecarError(f"could not write meta.yaml: {exc}") from exc
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    return merged
