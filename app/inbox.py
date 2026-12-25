# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Inbox request validation for link intake."""
from __future__ import annotations

from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .guides import MAX_GUIDE_URL_LENGTH, GuideValidationError, normalize_optional_guide_url
from .inbound import (
    InboundValidationError,
    normalize_category,
    normalize_target_device,
)

ALLOWED_SCHEMES = frozenset({"http", "https", "ftp"})
MAX_URL_LENGTH = 2048
MAX_TITLE_LENGTH = 200
MAX_NOTE_LENGTH = 2000
MAX_PLATFORM_LENGTH = 150


class InboxRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    url: str = Field(min_length=1, max_length=MAX_URL_LENGTH)
    title: str = Field(default="", max_length=MAX_TITLE_LENGTH)
    note: str = Field(default="", max_length=MAX_NOTE_LENGTH)
    guide_url: str = Field(default="", max_length=MAX_GUIDE_URL_LENGTH)
    force: bool = False
    platform: str = Field(default="", max_length=MAX_PLATFORM_LENGTH)
    kind: str = Field(default="", max_length=100)
    group: str = Field(default="", max_length=100)
    target_device: str = Field(default="")

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        if any(ch.isspace() for ch in value):
            raise ValueError("url must not contain whitespace")
        parts = urlsplit(value)
        if parts.scheme.lower() not in ALLOWED_SCHEMES:
            raise ValueError("url scheme must be http, https or ftp")
        if not parts.hostname:
            raise ValueError("url must include a host")
        return value

    @field_validator("guide_url")
    @classmethod
    def _check_guide_url(cls, value: str) -> str:
        try:
            return normalize_optional_guide_url(value)
        except GuideValidationError as exc:
            raise ValueError(str(exc)) from exc

    @model_validator(mode="after")
    def _check_category(self) -> InboxRequest:
        try:
            category = normalize_category(self.platform, self.kind, self.group)
        except InboundValidationError as exc:
            raise ValueError(str(exc)) from exc
        if category is None:
            if self.target_device:
                raise ValueError("target_device requires platform, kind and group")
            self.platform = self.kind = self.group = ""
        else:
            self.platform, self.kind, self.group = category
            try:
                self.target_device = normalize_target_device(self.target_device) or ""
            except InboundValidationError as exc:
                raise ValueError(str(exc)) from exc
        return self
