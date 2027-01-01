# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Synchronizes bundled helper scripts into the archive _tools directory."""
from __future__ import annotations

import logging
import os
import stat
import tempfile
from collections.abc import Sequence
from pathlib import Path

log = logging.getLogger(__name__)

TOOLS_DIR_NAME = "_tools"
MANAGED_TOOLS = (
    "usb-mirror.ps1",
    "UsbMirrorCore.cs",
    "usb-mirror-tool.cmd",
    "usb-mirror-tool-all.cmd",
    "usb-mirror-tool-local.cmd",
    "usb-mirror-tool-cloud.cmd",
    "usb-mirror-tool-usbonly.cmd",
)
OBSOLETE_TOOLS = (
    "usb-mirror.cmd",
    "usb-mirror-all.cmd",
    "usb-mirror-local.cmd",
    "usb-mirror-cloud.cmd",
    "usb-mirror-usbonly.cmd",
    "usb-mirror-analyze.cmd",
)
DEFAULT_SOURCE_DIR = Path(__file__).resolve().parent.parent / "scripts"


def _is_symlink(path: Path) -> bool:
    try:
        return stat.S_ISLNK(path.lstat().st_mode)
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _sync_tools_root(archive_root: Path, source: Path) -> list[str]:
    tools_dir = archive_root / TOOLS_DIR_NAME
    if _is_symlink(tools_dir):
        log.warning("refusing to synchronize tools: %s is a symlink", tools_dir)
        return []
    if tools_dir.exists() and not tools_dir.is_dir():
        log.warning("refusing to synchronize tools: %s is not a directory", tools_dir)
        return []
    try:
        tools_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        log.warning("cannot create tools directory %s: %s", tools_dir, exc)
        return []

    updated: list[str] = []
    for name in MANAGED_TOOLS:
        src = source / name
        try:
            data = src.read_bytes()
        except OSError as exc:
            log.warning("cannot read bundled tool %s: %s", src, exc)
            continue
        dst = tools_dir / name
        if _is_symlink(dst):
            log.warning("refusing to overwrite symlink %s", dst)
            continue
        if dst.exists() and not dst.is_file():
            log.warning("refusing to overwrite non-file %s", dst)
            continue
        try:
            if dst.is_file() and dst.read_bytes() == data:
                continue
        except OSError as exc:
            log.warning("cannot read existing tool %s: %s", dst, exc)
            continue

        temp_path: str | None = None
        try:
            fd, temp_path = tempfile.mkstemp(prefix=f".{name}.", suffix=".tmp", dir=tools_dir)
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temp_path, 0o644)
            os.replace(temp_path, dst)
            temp_path = None
            updated.append(name)
        except OSError as exc:
            log.warning("cannot write tool %s: %s", dst, exc)
        finally:
            if temp_path is not None:
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass

    removed: list[str] = []
    for name in OBSOLETE_TOOLS:
        path = tools_dir / name
        if _is_symlink(path):
            log.warning("refusing to remove symlink %s", path)
            continue
        if not path.exists():
            continue
        if not path.is_file():
            log.warning("refusing to remove non-file %s", path)
            continue
        try:
            path.unlink()
            removed.append(name)
        except OSError as exc:
            log.warning("cannot remove obsolete tool %s: %s", path, exc)
    if removed:
        log.info(
            "removed obsolete archive tools in %s: %s", tools_dir, ", ".join(removed)
        )

    if updated:
        log.info("synchronized archive tools in %s: %s", tools_dir, ", ".join(updated))
    return updated


def sync_tools(
    archive_root: Path,
    source_dir: Path | None = None,
    extra_roots: Sequence[Path] = (),
) -> list[str]:
    """Sync managed helper scripts into _tools for the local and extra archive roots."""
    source = source_dir or DEFAULT_SOURCE_DIR
    updated: list[str] = []
    for index, root in enumerate((archive_root, *extra_roots)):
        if index > 0 and not root.is_dir():
            log.warning("skipping tool synchronization for unavailable root %s", root)
            continue
        for name in _sync_tools_root(root, source):
            if name not in updated:
                updated.append(name)
    return updated
