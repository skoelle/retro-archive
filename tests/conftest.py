# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.fixtures.fake_aria2 import FakeAria2

ENV_VARS = (
    "ARCHIVE_ROOT",
    "CONFIG_DIR",
    "INBOX_TOKEN",
    "ARIA2_RPC_URL",
    "ARIA2_SECRET",
    "HEALTHCHECK_URL",
    "PUID",
    "PGID",
    "TZ",
    "LOG_LEVEL",
)


@pytest.fixture
def clean_env(monkeypatch):
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


@pytest.fixture
def cfg(tmp_path, clean_env) -> Settings:
    return Settings(archive_root=tmp_path / "archive", config_dir=tmp_path / "config")


@pytest.fixture
def client(cfg):
    with TestClient(create_app(cfg, start_background=False)) as c:
        yield c


@pytest.fixture
def fake_aria2() -> FakeAria2:
    return FakeAria2()
