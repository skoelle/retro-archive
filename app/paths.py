# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Safe path helpers and ignore rules for the archive tree."""
from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

_BAD_CHARS = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]')
IGNORED_NAMES = frozenset({"@eaDir", "#recycle", "#snapshot", ".DS_Store"})


def is_ignored(name: str) -> bool:
    """True for metadata folders and hidden/system names the scanner skips."""
    return not name or name.startswith(("_", ".")) or name in IGNORED_NAMES


def validate_segment(
    value: str,
    label: str,
    *,
    strip: bool = True,
    max_length: int = 150,
    allow_hidden_prefix: bool = False,
) -> str:
    """Validate a single safe folder name segment."""
    cleaned = (value or "").strip() if strip else value or ""
    if not cleaned or len(cleaned) > max_length:
        raise ValueError(f"{label} must be 1-{max_length} characters")
    if any(ord(char) < 32 or ord(char) == 127 for char in cleaned):
        raise ValueError(f"{label} contains control characters")
    if "/" in cleaned or "\\" in cleaned or "\x00" in cleaned:
        raise ValueError(f"{label} contains invalid characters")
    if cleaned in (".", "..") or cleaned in IGNORED_NAMES:
        raise ValueError(f"{label} is not allowed")
    if not allow_hidden_prefix and cleaned.startswith(("_", ".")):
        raise ValueError(f"{label} is not allowed")
    if len(PurePosixPath(cleaned).parts) != 1:
        raise ValueError(f"{label} must be a single folder name")
    return cleaned


def safe_child(root: Path, relative: str, *, allow_hidden: bool = False) -> Path:
    """Join a user-supplied relative path under root, rejecting traversal."""
    if not relative or "\x00" in relative or "\\" in relative:
        raise ValueError("empty or invalid path")
    rel = PurePosixPath(relative)
    if rel.is_absolute():
        raise ValueError("absolute paths are not allowed")
    parts = [p for p in rel.parts if p not in ("", ".")]
    if not parts or any(
        p == ".." or (not allow_hidden and is_ignored(p)) for p in parts
    ):
        raise ValueError("invalid path")
    return root.joinpath(*parts)


def relative_inbound_path(inbound_dir: Path, aria2_dir: str, file_path: str) -> str:
    """Convert an aria2-reported file path to a safe path relative to inbound_dir."""
    if not file_path or "\x00" in file_path or "\\" in file_path:
        raise ValueError("invalid file path")
    path = PurePosixPath(file_path)
    root = PurePosixPath(inbound_dir.as_posix())
    if path.is_absolute():
        if path.is_relative_to(root):
            rel = path.relative_to(root)
        else:
            aria_root = PurePosixPath(aria2_dir) if aria2_dir else None
            if aria_root is None or not aria_root.is_absolute():
                raise ValueError("file is outside the inbound directory")
            if not path.is_relative_to(aria_root):
                raise ValueError("file is outside the inbound directory")
            rel = path.relative_to(aria_root)
        relative = rel.as_posix()
    else:
        relative = path.as_posix()
    checked = PurePosixPath(relative)
    parts = [part for part in checked.parts if part not in ("", ".")]
    if checked.is_absolute() or not parts or any(part == ".." for part in parts):
        raise ValueError("invalid relative file path")
    return relative


def sanitize_name(name: str, max_bytes: int = 150) -> str:
    """Build a single safe folder name from user input."""
    cleaned = _BAD_CHARS.sub(" ", name or "")
    cleaned = cleaned.replace("..", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    encoded = cleaned.encode("utf-8")
    if len(encoded) > max_bytes:
        cleaned = encoded[:max_bytes].decode("utf-8", errors="ignore").rstrip(" .")
    if not cleaned:
        raise ValueError("empty name")
    return cleaned
