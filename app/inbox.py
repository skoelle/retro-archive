# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Inbox request validation for link intake."""
from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .aria2 import torrent_url_kind
from .guides import MAX_GUIDE_URL_LENGTH, GuideValidationError, normalize_optional_guide_url
from .inbound import (
    InboundValidationError,
    normalize_category,
    normalize_target_device,
)
from .locations import LOCAL, LocationError, parse_location
from .paths import validate_segment

ALLOWED_SCHEMES = frozenset({"http", "https", "ftp"})
MAX_URL_LENGTH = 2048
MAX_MAGNET_LENGTH = 8192
MAX_URLS = 500
MAX_URL_FIELD_LENGTH = 1_000_000
MAX_TITLE_LENGTH = 200
MAX_MULTI_TITLE_LENGTH = 150
MAX_NOTE_LENGTH = 2000
MAX_PLATFORM_LENGTH = 150


def _has_whitespace(value: str) -> bool:
    return any(ch.isspace() for ch in value)


def _validate_url(value: str) -> str:
    if _has_whitespace(value):
        raise ValueError("url must not contain whitespace")
    if len(value) > MAX_URL_LENGTH:
        raise ValueError(f"url must be at most {MAX_URL_LENGTH} characters")
    parts = urlsplit(value)
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise ValueError("url scheme must be http, https or ftp")
    if not parts.hostname:
        raise ValueError("url must include a host")
    return value


def _valid_btih(value: str) -> bool:
    prefix = "urn:btih:"
    if value.lower().startswith(prefix):
        digest = value[len(prefix) :]
    elif value.lower().startswith("urn:btmh:"):
        return False
    else:
        return False
    if len(digest) == 40:
        return all(ch in "0123456789abcdefABCDEF" for ch in digest)
    if len(digest) == 32:
        return all(ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567" for ch in digest.upper())
    return False


def _validate_magnet(value: str) -> str:
    if _has_whitespace(value):
        raise ValueError("magnet url must not contain whitespace")
    if len(value) > MAX_MAGNET_LENGTH:
        raise ValueError(f"magnet url must be at most {MAX_MAGNET_LENGTH} characters")
    if not value.lower().startswith("magnet:?"):
        raise ValueError("magnet url must start with magnet:?")
    query = value.split("?", 1)[1]
    try:
        params = parse_qs(query, keep_blank_values=True, strict_parsing=False)
    except ValueError as exc:
        raise ValueError("invalid magnet url") from exc
    if not any(_valid_btih(item) for item in params.get("xt", ())):
        raise ValueError("magnet url must include a valid btih xt parameter")
    return value


def normalize_download_urls(url: str, urls: list[str] | None = None) -> list[str]:
    """Parse a single URL, newline-separated URLs or an explicit URL list."""
    if urls is not None:
        if (url or "").strip():
            raise ValueError("provide url or urls, not both")
        candidates = []
        for item in urls:
            if not isinstance(item, str):
                raise ValueError("urls must contain strings")
            cleaned = item.strip()
            if not cleaned:
                raise ValueError("urls must not contain empty entries")
            candidates.append(cleaned)
    else:
        candidates = [line.strip() for line in (url or "").splitlines() if line.strip()]
    if not candidates:
        raise ValueError("url is required")
    if len(candidates) > MAX_URLS:
        raise ValueError(f"at most {MAX_URLS} urls are allowed")
    parsed: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        if candidate.lower().startswith("magnet:"):
            clean = _validate_magnet(candidate)
        else:
            clean = _validate_url(candidate)
        if clean in seen:
            raise ValueError("duplicate url in request")
        seen.add(clean)
        parsed.append(clean)
    if len(parsed) > 1:
        kinds = {torrent_url_kind(item) for item in parsed}
        if "magnet" in kinds:
            raise ValueError("magnet urls are only supported as single-url jobs")
        if "torrent" in kinds:
            raise ValueError("torrent urls are only supported as single-url jobs")
    return parsed


class InboxRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    url: str = Field(default="", max_length=MAX_URL_FIELD_LENGTH)
    urls: list[str] | None = None
    title: str = Field(default="", max_length=MAX_TITLE_LENGTH)
    note: str = Field(default="", max_length=MAX_NOTE_LENGTH)
    guide_url: str = Field(default="", max_length=MAX_GUIDE_URL_LENGTH)
    force: bool = False
    platform: str = Field(default="", max_length=MAX_PLATFORM_LENGTH)
    kind: str = Field(default="", max_length=100)
    group: str = Field(default="", max_length=100)
    target_device: str = Field(default="")
    location: str = Field(default="", max_length=20)

    @field_validator("guide_url")
    @classmethod
    def _check_guide_url(cls, value: str) -> str:
        try:
            return normalize_optional_guide_url(value)
        except GuideValidationError as exc:
            raise ValueError(str(exc)) from exc

    @model_validator(mode="after")
    def _check_request(self) -> InboxRequest:
        parsed = normalize_download_urls(self.url, self.urls)
        self.url = parsed[0]
        self.urls = parsed
        if len(parsed) > 1:
            if not self.title:
                raise ValueError("title is required for multiple urls")
            try:
                self.title = validate_segment(
                    self.title,
                    "title",
                    max_length=MAX_MULTI_TITLE_LENGTH,
                )
            except ValueError as exc:
                raise ValueError(
                    f"title must be a safe folder name for multiple urls: {exc}"
                ) from exc
        try:
            category = normalize_category(self.platform, self.kind, self.group)
        except InboundValidationError as exc:
            raise ValueError(str(exc)) from exc
        try:
            parsed_location = parse_location(self.location)
        except LocationError as exc:
            raise ValueError(str(exc)) from exc
        if category is None:
            if self.target_device:
                raise ValueError("target_device requires platform, kind and group")
            if parsed_location != LOCAL:
                raise ValueError("location requires platform, kind and group")
            self.platform = self.kind = self.group = ""
            self.location = LOCAL
        else:
            self.platform, self.kind, self.group = category
            self.location = parsed_location
            try:
                self.target_device = normalize_target_device(self.target_device) or ""
            except InboundValidationError as exc:
                raise ValueError(str(exc)) from exc
            if self.group == "12_Device_Installations" and not self.target_device:
                raise ValueError("target_device is required for device installations")
        return self
