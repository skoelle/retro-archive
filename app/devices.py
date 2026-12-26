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


@dataclass(frozen=True)
class DeviceConfigReport:
    catalog: DeviceCatalog
    status: str
    issues: tuple[str, ...] = ()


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


def load_devices_report(config_dir: Path) -> DeviceConfigReport:
    """Load devices.yaml and return the catalog plus status and configuration issues."""
    path = devices_path(config_dir)
    issues: list[str] = []

    def report(status: str, catalog: DeviceCatalog | None = None) -> DeviceConfigReport:
        return DeviceConfigReport(catalog or DeviceCatalog(), status, tuple(issues))

    try:
        if path.is_symlink():
            issues.append(f"ignoring symlinked device config {path}")
            return report("invalid")
        if not path.exists():
            return report("missing")
        if not path.is_file():
            issues.append(f"ignoring non-file device config {path}")
            return report("invalid")
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        issues.append(f"cannot load device config {path}: {exc}")
        return report("invalid")
    if data is None:
        return report("ok")
    if not isinstance(data, dict):
        issues.append(f"device config {path} must be a mapping")
        return report("invalid")
    raw_devices = data.get("devices", [])
    if not isinstance(raw_devices, list):
        issues.append(f"device config {path}: devices must be a list")
        return report("invalid")
    devices: list[Device] = []
    seen_names: set[str] = set()
    for index, item in enumerate(raw_devices, start=1):
        if not isinstance(item, dict):
            issues.append(f"device config {path}: entry {index} is not a mapping")
            continue
        name = _clean_text(item.get("name"), MAX_DEVICE_NAME_LENGTH)
        if name is None:
            issues.append(f"device config {path}: entry {index} has no valid name")
            continue
        folded_name = name.casefold()
        if folded_name in seen_names:
            issues.append(f"device config {path}: duplicate device name {name}")
            continue
        raw_aliases = item.get("aliases", [])
        if raw_aliases is None:
            raw_aliases = []
        elif isinstance(raw_aliases, str):
            raw_aliases = [raw_aliases]
        if not isinstance(raw_aliases, list):
            issues.append(
                f"device config {path}: entry {index} aliases must be a list"
            )
            raw_aliases = []
        aliases: list[str] = []
        seen_aliases = {folded_name}
        for raw_alias in raw_aliases:
            alias = _clean_text(raw_alias, MAX_ALIAS_LENGTH)
            if alias is None:
                issues.append(
                    f"device config {path}: entry {index} has an invalid alias"
                )
                continue
            folded_alias = alias.casefold()
            if folded_alias in seen_aliases:
                continue
            seen_aliases.add(folded_alias)
            aliases.append(alias)
        seen_names.add(folded_name)
        devices.append(Device(name, tuple(aliases)))
    return report("invalid" if issues else "ok", DeviceCatalog(tuple(devices)))


def load_devices(config_dir: Path) -> DeviceCatalog:
    """Load <CONFIG_DIR>/devices.yaml; unreadable or malformed input yields no devices."""
    report = load_devices_report(config_dir)
    for issue in report.issues:
        log.warning("%s", issue)
    return report.catalog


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
