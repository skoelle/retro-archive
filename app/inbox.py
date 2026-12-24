# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Inbox request validation for link intake."""
from __future__ import annotations

from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

ALLOWED_SCHEMES = frozenset({"http", "https", "ftp"})
MAX_URL_LENGTH = 2048
MAX_TITLE_LENGTH = 200
MAX_NOTE_LENGTH = 2000


class InboxRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    url: str = Field(min_length=1, max_length=MAX_URL_LENGTH)
    title: str = Field(default="", max_length=MAX_TITLE_LENGTH)
    note: str = Field(default="", max_length=MAX_NOTE_LENGTH)
    force: bool = False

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
