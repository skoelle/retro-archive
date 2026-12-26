# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

from pathlib import Path

from app import db, scanner, search
from app.config import Settings


def _indexed(tmp_path: Path, sample_archive: Path) -> None:
    cfg = Settings(archive_root=sample_archive, config_dir=tmp_path / "config")
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(sample_archive) == 4


def test_archive_groups_counts_and_sizes(tmp_path, sample_archive):
    _indexed(tmp_path, sample_archive)
    assert search.archive_groups() == [
        {
            "group": "01_Collections",
            "platform": "Amiga",
            "entry_count": 1,
            "total_bytes": 123456789,
        },
        {"group": "02_Games", "platform": "Dreamcast", "entry_count": 1, "total_bytes": 0},
        {"group": "11_Device_Images", "platform": "MiSTer", "entry_count": 1, "total_bytes": 0},
        {"group": "81_Misc_Emulators", "platform": "DOS_WIN", "entry_count": 1, "total_bytes": 0},
    ]


def test_archive_groups_splits_platforms_and_totals_sizes(tmp_path, sample_archive):
    atari = sample_archive / "01_Collections" / "Atari ST" / "AtariDemo"
    atari.mkdir(parents=True)
    (atari / "meta.yaml").write_text(
        "schema: 1\ntitle: \"Atari Demo\"\nkind: collection\nplatform: Atari ST\n"
        "size_bytes: 2048\n",
        encoding="utf-8",
    )
    second_amiga = sample_archive / "01_Collections" / "Amiga" / "AmigaTools"
    second_amiga.mkdir(parents=True)
    (second_amiga / "meta.yaml").write_text(
        "schema: 1\ntitle: \"Amiga Tools\"\nkind: tool\nplatform: Amiga\nsize_bytes: 1000\n",
        encoding="utf-8",
    )
    cfg = Settings(archive_root=sample_archive, config_dir=tmp_path / "config")
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(sample_archive) == 6
    groups = search.archive_groups()
    assert groups[0] == {
        "group": "01_Collections",
        "platform": "Amiga",
        "entry_count": 2,
        "total_bytes": 123457789,
    }
    assert groups[1] == {
        "group": "01_Collections",
        "platform": "Atari ST",
        "entry_count": 1,
        "total_bytes": 2048,
    }
    assert len(groups) == 5


def test_archive_entries_sections_and_pagination(tmp_path, sample_archive):
    _indexed(tmp_path, sample_archive)
    result = search.archive_entries()
    assert result["total"] == 4
    assert [section["group"] for section in result["sections"]] == [
        "01_Collections",
        "02_Games",
        "11_Device_Images",
        "81_Misc_Emulators",
    ]
    assert [item["title"] for item in result["items"]] == [
        "AmigaVision 2024",
        "ReDream",
        "MiSTer Image Pack",
        "DOSBox Staging",
    ]
    assert result["items"][0]["group_name"] == "01_Collections"
    assert result["items"][0]["tags"] == ["amiga", "aga"]
    assert result["items"][0]["usb"] is True

    first = search.archive_entries(limit=2, offset=0)
    second = search.archive_entries(limit=2, offset=2)
    assert first["total"] == 4 and len(first["items"]) == 2
    assert [item["title"] for item in first["items"]] == [
        "AmigaVision 2024",
        "ReDream",
    ]
    assert [item["title"] for item in second["items"]] == [
        "MiSTer Image Pack",
        "DOSBox Staging",
    ]
    assert len(first["sections"]) == 2 and len(second["sections"]) == 2

    beyond = search.archive_entries(limit=2, offset=99)
    assert beyond == {"total": 4, "items": [], "sections": []}
    assert search.archive_entries(limit=0)["items"][0]["title"] == "AmigaVision 2024"
    assert search.archive_entries(offset=-5)["items"][0]["title"] == "AmigaVision 2024"


def test_archive_entries_group_filter(tmp_path, sample_archive):
    _indexed(tmp_path, sample_archive)
    games = search.archive_entries(group="02_Games")
    assert games["total"] == 1
    assert [item["title"] for item in games["items"]] == ["ReDream"]
    assert [section["group"] for section in games["sections"]] == ["02_Games"]
    collections = search.archive_entries(limit=1, offset=0, group="01_Collections")
    assert collections["total"] == 1
    assert [item["title"] for item in collections["items"]] == ["AmigaVision 2024"]
    assert search.archive_entries(group="99_Other") == {
        "total": 0,
        "items": [],
        "sections": [],
    }
    assert search.archive_entries(group="02")["total"] == 0
    assert search.archive_entries(group=" 01_Collections ")["total"] == 1


def test_archive_entries_platform_filter(tmp_path, sample_archive):
    _indexed(tmp_path, sample_archive)
    atari = sample_archive / "01_Collections" / "Atari ST" / "AtariDemo"
    atari.mkdir(parents=True)
    (atari / "meta.yaml").write_text(
        "schema: 1\ntitle: \"Atari Demo\"\nkind: collection\nplatform: Atari ST\n",
        encoding="utf-8",
    )
    unassigned = sample_archive / "01_Collections" / "General" / "NoPlatform"
    unassigned.mkdir(parents=True)
    (unassigned / "meta.yaml").write_text(
        "schema: 1\ntitle: \"No Platform\"\nkind: collection\nplatform: \"\"\n",
        encoding="utf-8",
    )
    assert scanner.rebuild_index(sample_archive) == 6

    amiga = search.archive_entries(group="01_Collections", platform="Amiga")
    assert amiga["total"] == 1
    assert [item["title"] for item in amiga["items"]] == ["AmigaVision 2024"]
    assert [section["platform"] for section in amiga["sections"]] == ["Amiga"]

    atari_only = search.archive_entries(group="01_Collections", platform="Atari ST")
    assert atari_only["total"] == 1
    assert [item["title"] for item in atari_only["items"]] == ["Atari Demo"]
    assert search.archive_entries(platform="Atari ST")["total"] == 1

    empty_platform = search.archive_entries(group="01_Collections", platform="")
    assert empty_platform["total"] == 1
    assert [item["title"] for item in empty_platform["items"]] == ["No Platform"]
    assert search.archive_entries(group="01_Collections")["total"] == 3
    assert search.archive_entries(platform="")["total"] == 1

    assert search.archive_entries(group="02_Games", platform="Amiga") == {
        "total": 0,
        "items": [],
        "sections": [],
    }
