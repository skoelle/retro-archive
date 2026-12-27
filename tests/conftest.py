# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.fixtures.fake_aria2 import FakeAria2

ENV_VARS = (
    "ARCHIVE_ROOT",
    "ARCHIVE_CLOUD_ROOT",
    "CONFIG_DIR",
    "BACKUP_DIR",
    "BACKUP_KEEP",
    "ARIA2_RPC_URL",
    "ARIA2_SECRET",
    "HEALTHCHECK_URL",
    "PUID",
    "PGID",
    "TZ",
    "LOG_LEVEL",
    "APP_COMMIT",
    "APP_BUILD_TIME",
)


@pytest.fixture
def clean_env(monkeypatch):
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


@pytest.fixture
def cfg(tmp_path, clean_env) -> Settings:
    return Settings(
        archive_root=tmp_path / "archive",
        config_dir=tmp_path / "config",
        backup_dir=tmp_path / "backup",
    )


@pytest.fixture
def client(cfg):
    with TestClient(create_app(cfg, start_background=False)) as c:
        yield c


@pytest.fixture
def fake_aria2() -> FakeAria2:
    return FakeAria2()


@pytest.fixture
def sample_archive(tmp_path) -> Path:
    root = tmp_path / "sample-archive"
    root.mkdir()

    def write_entry(relative: str, meta: str) -> Path:
        folder = root / relative
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "meta.yaml").write_text(meta, encoding="utf-8")
        return folder

    amiga = write_entry(
        "01_Collections/Amiga/AmigaVision",
        """schema: 1
title: "AmigaVision 2024"
kind: collection
platform: Amiga
target_device: null
packaging: folder
needs_extract: false
size_bytes: 123456789
source:
  url: "https://example.org/amigavision.7z"
  added: "2026-12-24"
tags: [amiga, aga]
no_usb: true
usb: false
duplicate_of: null
notes: "AGA demo pack"
custom_key: "keep me"
""",
    )
    (amiga / "disk.hdf").write_bytes(b"hdf-content")

    write_entry(
        "02_Games/Dreamcast/ReDream",
        """schema: 1
title: "ReDream"
kind: game
platform: Dreamcast
""",
    )
    write_entry(
        "11_Device_Images/MiSTer/ImagePack",
        """schema: 1
title: "MiSTer Image Pack"
kind: device_image
platform: MiSTer
packaging: image
tags: [mister, image]
notes: "firmware and cores"
""",
    )
    write_entry(
        "81_Misc_Emulators/DOS_WIN/DOSBox",
        """schema: 1
title: "DOSBox Staging"
kind: emulator
platform: DOS_WIN
tags: [dos, emulator]
notes: "PC emulator"
""",
    )
    write_entry(
        "01_Collections/Amiga/AmigaVision/InnerEntry",
        "schema: 1\ntitle: \"Nested Entry\"\nkind: collection\nplatform: Amiga\n",
    )
    broken = root / "02_Games" / "PS2" / "Broken"
    broken.mkdir(parents=True)
    (broken / "meta.yaml").write_text("title: [broken\n", encoding="utf-8")
    for relative in ("_workbench/NotEntry", "@eaDir/Thing", ".cache/HiddenEntry"):
        write_entry(
            relative,
            "schema: 1\ntitle: \"Ignored\"\nkind: collection\nplatform: Amiga\n",
        )

    inbound = root / "_inbound"
    inbound.mkdir()
    (inbound / "lone.zip").write_bytes(b"PK\x03\x04lone-archive-data")
    (inbound / "lone.zip.aria2").write_text("control", encoding="utf-8")
    (inbound / "boot.img").write_bytes(b"image-data" * 100)
    pack = inbound / "Pack Folder"
    pack.mkdir()
    for index in range(1, 26):
        (pack / f"part_{index:03d}.bin").write_bytes(bytes([index]) * index)
    return root
