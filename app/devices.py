# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Loads configured device names and derives target devices for device images."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

log = logging.getLogger(__name__)
DEVICES_FILE_NAME = "devices.yaml"
MAX_DEVICE_NAME_LENGTH = 100
MAX_ALIAS_LENGTH = 150


@dataclass(frozen=True)
class Device:
    name: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class DeviceCatalog:
    devices: tuple[Device, ...] = ()

    def _matches(self, text: str, *, exact: bool) -> str | None:
        normalized = _normalize(text)
        if not normalized:
            return None
        pairs: list[tuple[str, str]] = []
        for device in self.devices:
            for value in (device.name, *device.aliases):
                key = _normalize(value)
                if key:
                    pairs.append((key, device.name))
        for key, name in sorted(pairs, key=lambda pair: len(pair[0]), reverse=True):
            if normalized == key if exact else key in normalized:
                return name
        return None

    def match_exact(self, text: str) -> str | None:
        """Return the canonical device name matching the full normalized text."""
        return self._matches(text, exact=True)

    def match_anywhere(self, text: str) -> str | None:
        """Return the canonical device name whose name or alias occurs in the text."""
        return self._matches(text, exact=False)


def _normalize(text: str) -> str:
    return "".join(char for char in (text or "").casefold() if char.isalnum())


def _clean_text(value: Any, max_length: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned or len(cleaned) > max_length:
        return None
    if any(ord(char) < 32 or ord(char) == 127 for char in cleaned):
        return None
    return cleaned


def devices_path(config_dir: Path) -> Path:
    return config_dir / DEVICES_FILE_NAME


def load_devices(config_dir: Path) -> DeviceCatalog:
    """Load <CONFIG_DIR>/devices.yaml; unreadable or malformed input yields no devices."""
    path = devices_path(config_dir)
    try:
        if path.is_symlink():
            log.warning("ignoring symlinked device config %s", path)
            return DeviceCatalog()
        if not path.exists():
            return DeviceCatalog()
        if not path.is_file():
            log.warning("ignoring non-file device config %s", path)
            return DeviceCatalog()
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        log.warning("cannot load device config %s: %s", path, exc)
        return DeviceCatalog()
    if data is None:
        return DeviceCatalog()
    if not isinstance(data, dict):
        log.warning("device config %s must be a mapping", path)
        return DeviceCatalog()
    raw_devices = data.get("devices", [])
    if not isinstance(raw_devices, list):
        log.warning("device config %s: devices must be a list", path)
        return DeviceCatalog()
    devices: list[Device] = []
    seen_names: set[str] = set()
    for index, item in enumerate(raw_devices, start=1):
        if not isinstance(item, dict):
            log.warning("device config %s: entry %d is not a mapping", path, index)
            continue
        name = _clean_text(item.get("name"), MAX_DEVICE_NAME_LENGTH)
        if name is None:
            log.warning("device config %s: entry %d has no valid name", path, index)
            continue
        folded_name = name.casefold()
        if folded_name in seen_names:
            log.warning("device config %s: duplicate device name %s", path, name)
            continue
        raw_aliases = item.get("aliases", [])
        if raw_aliases is None:
            raw_aliases = []
        elif isinstance(raw_aliases, str):
            raw_aliases = [raw_aliases]
        if not isinstance(raw_aliases, list):
            log.warning(
                "device config %s: entry %d aliases must be a list", path, index
            )
            raw_aliases = []
        aliases: list[str] = []
        seen_aliases = {folded_name}
        for raw_alias in raw_aliases:
            alias = _clean_text(raw_alias, MAX_ALIAS_LENGTH)
            if alias is None:
                log.warning(
                    "device config %s: entry %d has an invalid alias", path, index
                )
                continue
            folded_alias = alias.casefold()
            if folded_alias in seen_aliases:
                continue
            seen_aliases.add(folded_alias)
            aliases.append(alias)
        seen_names.add(folded_name)
        devices.append(Device(name, tuple(aliases)))
    return DeviceCatalog(tuple(devices))


def device_names(catalog: DeviceCatalog) -> list[str]:
    return [device.name for device in catalog.devices]


def canonical_device(catalog: DeviceCatalog, value: str) -> str | None:
    """Return the configured canonical spelling for a name or alias, else the trimmed input."""
    cleaned = (value or "").strip()
    if not cleaned:
        return None
    normalized = _normalize(cleaned)
    for device in catalog.devices:
        values = (device.name, *device.aliases)
        if any(_normalize(item) == normalized for item in values):
            return device.name
    return cleaned


def derive_device(
    catalog: DeviceCatalog,
    *,
    relative_path: str = "",
    entry_name: str = "",
    title: str = "",
    source_url: str | None = None,
) -> str | None:
    """Derive a canonical device from the path folder, entry name, title or source URL."""
    parts = PurePosixPath(relative_path).parts if relative_path else ()
    if len(parts) >= 2:
        folder_device = catalog.match_exact(parts[1])
        if folder_device is not None:
            return folder_device
    for value in (entry_name, title, source_url or ""):
        matched = catalog.match_anywhere(value)
        if matched is not None:
            return matched
    return None
