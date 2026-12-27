# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Reads platform and device logos from the archive _logos directory."""
from __future__ import annotations

import logging
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping
from urllib.parse import quote

from .paths import is_ignored

log = logging.getLogger(__name__)

LOGOS_DIR_NAME = "_logos"
PLATFORMS_DIR_NAME = "platforms"
DEVICES_DIR_NAME = "devices"

SUPPORTED_EXTENSIONS: tuple[tuple[str, str], ...] = (
    (".svg", "image/svg+xml"),
    (".webp", "image/webp"),
    (".png", "image/png"),
    (".jpg", "image/jpeg"),
    (".jpeg", "image/jpeg"),
)

LOGO_RESPONSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"
    ),
}

_MEDIA_TYPES = dict(SUPPORTED_EXTENSIONS)
_EXTENSION_RANK = {extension: rank for rank, (extension, _media_type) in enumerate(SUPPORTED_EXTENSIONS)}


@dataclass(frozen=True)
class Logo:
    path: Path
    media_type: str


@dataclass(frozen=True)
class LogoCatalog:
    platforms: Mapping[str, Logo] = field(default_factory=dict)
    devices: Mapping[str, Logo] = field(default_factory=dict)

    def platform_url(self, name: str) -> str | None:
        return _url("platform", self.platforms, name)

    def device_url(self, name: str) -> str | None:
        return _url("device", self.devices, name)

    def lookup(self, kind: str, name: str) -> Logo | None:
        if kind == "platform":
            return self.platforms.get(normalize_name(name))
        if kind == "device":
            return self.devices.get(normalize_name(name))
        return None


def normalize_name(value: str) -> str:
    """Normalize a platform or device name for logo matching."""
    text = value if isinstance(value, str) else ""
    return "".join(char for char in text.casefold() if char.isalnum())


def _url(kind: str, mapping: Mapping[str, Logo], name: str) -> str | None:
    key = normalize_name(name)
    if not key or key not in mapping:
        return None
    return f"/logos/{kind}/{quote(key, safe='')}"


def _is_real_directory(path: Path) -> bool:
    try:
        mode = path.lstat().st_mode
    except OSError:
        return False
    return stat.S_ISDIR(mode)


def _is_regular_file(path: Path) -> bool:
    try:
        mode = path.lstat().st_mode
    except OSError:
        return False
    return stat.S_ISREG(mode)


def _scan_directory(directory: Path) -> dict[str, Logo]:
    if not directory.exists() and not directory.is_symlink():
        return {}
    if directory.is_symlink():
        log.warning("ignoring symlinked logo directory %s", directory)
        return {}
    if not _is_real_directory(directory):
        log.warning("ignoring non-directory logo path %s", directory)
        return {}
    try:
        entries = list(directory.iterdir())
    except OSError as exc:
        log.warning("cannot read logo directory %s: %s", directory, exc)
        return {}

    logos: dict[str, Logo] = {}
    candidates: list[tuple[int, str, Path, str]] = []
    for path in entries:
        name = path.name
        if is_ignored(name) or not _is_regular_file(path):
            continue
        extension = path.suffix.lower()
        rank = _EXTENSION_RANK.get(extension)
        if rank is None:
            continue
        key = normalize_name(path.stem)
        if not key:
            continue
        candidates.append((rank, name.casefold(), path, extension))
    for rank, _name, path, extension in sorted(candidates, key=lambda item: (item[0], item[1])):
        key = normalize_name(path.stem)
        if key in logos:
            log.warning("ignoring duplicate logo %s for %s", path, key)
            continue
        logos[key] = Logo(path=path, media_type=_MEDIA_TYPES[extension])
    return logos


def _load_from_root(root: Path) -> LogoCatalog:
    try:
        platforms = _scan_directory(root / PLATFORMS_DIR_NAME)
        devices = _scan_directory(root / DEVICES_DIR_NAME)
    except Exception as exc:  # noqa: BLE001
        log.warning("cannot load logos from %s: %s", root, exc)
        return LogoCatalog()
    return LogoCatalog(platforms=platforms, devices=devices)


def _merge_cloud_first(cloud: LogoCatalog, local: LogoCatalog) -> LogoCatalog:
    platforms = dict(cloud.platforms)
    for key, logo in local.platforms.items():
        platforms.setdefault(key, logo)
    devices = dict(cloud.devices)
    for key, logo in local.devices.items():
        devices.setdefault(key, logo)
    return LogoCatalog(platforms=platforms, devices=devices)


def load_logos(archive_root: Path, cloud_root: Path | None = None) -> LogoCatalog:
    """Load logos from cloud _logos (preferred) and local <ARCHIVE_ROOT>/_logos."""
    local = _load_from_root(archive_root / LOGOS_DIR_NAME)
    if cloud_root is None:
        return local
    cloud = _load_from_root(cloud_root / LOGOS_DIR_NAME)
    return _merge_cloud_first(cloud, local)
