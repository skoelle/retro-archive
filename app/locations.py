# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Configured archive locations and safe root resolution."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import Settings

LOCAL = "local"
CLOUD = "cloud"
LOCATION_IDS = (LOCAL, CLOUD)
LOCATION_LABELS = {LOCAL: "Local", CLOUD: "Cloud"}


class LocationError(ValueError):
    """An archive location is unknown or not configured."""


@dataclass(frozen=True)
class ArchiveLocation:
    id: str
    label: str
    root: Path


def parse_location(value: str | None) -> str:
    """Normalize a location value, defaulting to local."""
    cleaned = (value or "").strip().lower()
    if not cleaned:
        return LOCAL
    if cleaned not in LOCATION_IDS:
        raise LocationError(f"unknown location: {value}")
    return cleaned


def configured_locations(settings: Settings) -> list[ArchiveLocation]:
    """Return the local root and, when configured, the cloud root."""
    locations = [ArchiveLocation(LOCAL, LOCATION_LABELS[LOCAL], settings.archive_root)]
    if settings.cloud_root is not None:
        locations.append(ArchiveLocation(CLOUD, LOCATION_LABELS[CLOUD], settings.cloud_root))
    return locations


def location_ids(settings: Settings) -> list[str]:
    return [item.id for item in configured_locations(settings)]


def require_location(settings: Settings, value: str | None) -> str:
    """Normalize a location and reject cloud when it is not configured."""
    location = parse_location(value)
    if location == CLOUD and settings.cloud_root is None:
        raise LocationError("cloud archive location is not configured")
    return location


def root_for(settings: Settings, location: str | None) -> Path:
    """Return the filesystem root for a configured location."""
    clean = require_location(settings, location)
    if clean == CLOUD:
        assert settings.cloud_root is not None
        return settings.cloud_root
    return settings.archive_root


def label_for(location: str | None) -> str:
    try:
        clean = parse_location(location)
    except LocationError:
        return str(location or "")
    return LOCATION_LABELS[clean]
