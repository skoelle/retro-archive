# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

from app import db, scanner, search
from app.config import Settings


def _indexed(tmp_path, sample_archive):
    cfg = Settings(archive_root=sample_archive, config_dir=tmp_path / "config")
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(sample_archive) == 4
    return cfg


def test_empty_query_lists_all_sorted(tmp_path, sample_archive):
    _indexed(tmp_path, sample_archive)
    result = search.search_entries()
    assert result["total"] == 4
    assert result["total_bytes"] == 123456789
    assert [item["title"] for item in result["items"]] == [
        "AmigaVision 2024",
        "DOSBox Staging",
        "MiSTer Image Pack",
        "ReDream",
    ]
    amiga = next(item for item in result["items"] if item["title"] == "AmigaVision 2024")
    assert amiga["tags"] == ["amiga", "aga"]
    assert amiga["no_usb"] is True and amiga["needs_extract"] is False


def test_prefix_and_multi_token_search(tmp_path, sample_archive):
    _indexed(tmp_path, sample_archive)
    result = search.search_entries("Ami")
    assert result["total"] == 1 and result["items"][0]["title"] == "AmigaVision 2024"
    assert result["total_bytes"] == 123456789
    result = search.search_entries("ami")
    assert result["total"] == 1
    result = search.search_entries("Amiga 2024")
    assert result["total"] == 1
    result = search.search_entries("aga demo")
    assert result["total"] == 1 and result["items"][0]["title"] == "AmigaVision 2024"
    result = search.search_entries("amiga dreamcast")
    assert result["total"] == 0 and result["total_bytes"] == 0


def test_search_covers_indexed_fields(tmp_path, sample_archive):
    _indexed(tmp_path, sample_archive)
    assert search.search_entries("firmware")["items"][0]["title"] == "MiSTer Image Pack"
    assert search.search_entries("mister")["items"][0]["title"] == "MiSTer Image Pack"
    assert search.search_entries("ReDr")["items"][0]["title"] == "ReDream"
    assert search.search_entries("emulator")["items"][0]["title"] == "DOSBox Staging"
    assert search.search_entries("Visual")["total"] == 0


def test_filters_platform_and_kind(tmp_path, sample_archive):
    _indexed(tmp_path, sample_archive)
    assert [item["title"] for item in search.search_entries(platform="Amiga")["items"]] == [
        "AmigaVision 2024"
    ]
    assert [item["title"] for item in search.search_entries(kind="game")["items"]] == ["ReDream"]
    assert search.search_entries(platform="Amiga", kind="game")["total"] == 0
    assert search.search_entries("ami", platform="MiSTer")["total"] == 0
    assert search.search_entries(platform="DOS_WIN")["total"] == 1
    assert search.search_entries(platform=" Amiga ")["total"] == 1


def test_pagination_and_bounds(tmp_path, sample_archive):
    _indexed(tmp_path, sample_archive)
    first = search.search_entries(limit=2)
    second = search.search_entries(limit=2, offset=2)
    assert first["total"] == 4 and len(first["items"]) == 2
    assert second["total"] == 4 and len(second["items"]) == 2
    assert first["total_bytes"] == second["total_bytes"] == 123456789
    titles = [item["title"] for item in first["items"] + second["items"]]
    assert len(set(titles)) == 4
    assert search.search_entries(limit=2, offset=4)["items"] == []
    assert len(search.search_entries(limit=0)["items"]) == 1
    assert len(search.search_entries(limit=1000)["items"]) == 4
    assert search.search_entries(offset=-5)["items"][0]["title"] == "AmigaVision 2024"


def test_special_characters_do_not_break_fts(tmp_path, sample_archive):
    _indexed(tmp_path, sample_archive)
    for query in ['" OR 1=1 --', "()*: AND NOT", "...", "a/b-c", "Amiga*"]:
        result = search.search_entries(query)
        assert isinstance(result["total"], int)
        assert isinstance(result["items"], list)
    assert search.search_entries("...")["total"] == 4


def test_list_platforms_and_kinds(tmp_path, sample_archive):
    _indexed(tmp_path, sample_archive)
    assert search.list_platforms() == ["Amiga", "DOS_WIN", "Dreamcast", "MiSTer"]
    assert search.list_kinds() == ["collection", "device_image", "emulator", "game"]


def test_canonical_target_device_reuses_existing_spelling(tmp_path, sample_archive):
    _indexed(tmp_path, sample_archive)
    with db.session_scope() as conn:
        conn.execute(
            "INSERT INTO entries (path, folder_name, title, target_device) "
            "VALUES ('11_Device_Images/Amiga/First', 'First', 'First', 'The A1200')"
        )

    assert search.canonical_target_device("the-a1200") == "The A1200"
    assert search.canonical_target_device("  the a1200  ") == "The A1200"
    assert search.canonical_target_device("Pi 400") == "Pi 400"
    assert search.canonical_target_device("") == ""


def test_list_device_variants_groups_normalized_spellings(tmp_path, sample_archive):
    _indexed(tmp_path, sample_archive)
    with db.session_scope() as conn:
        conn.executemany(
            "INSERT INTO entries (path, folder_name, title, target_device) "
            "VALUES (?, ?, ?, ?)",
            [
                ("01_Collections/Amiga/One", "One", "One", "MiSTer"),
                ("01_Collections/Amiga/Two", "Two", "Two", "MiSTer"),
                ("01_Collections/Amiga/Three", "Three", "Three", "mister"),
                ("01_Collections/Amiga/Four", "Four", "Four", "Pi400"),
            ],
        )
    assert search.list_device_variants() == [
        {
            "key": "mister",
            "entry_count": 3,
            "devices": [
                {"device": "MiSTer", "entry_count": 2},
                {"device": "mister", "entry_count": 1},
            ],
        }
    ]


def test_device_filter_and_fts_index(tmp_path, sample_archive):
    _indexed(tmp_path, sample_archive)
    assert search.list_devices() == []
    folder = sample_archive / "11_Device_Images" / "MiSTer" / "ImagePack"
    meta = folder / "meta.yaml"
    meta.write_text(
        meta.read_text(encoding="utf-8") + "\ntarget_device: Pi400\n",
        encoding="utf-8",
    )
    assert scanner.rebuild_index(sample_archive) == 4
    assert search.list_devices() == ["Pi400"]
    result = search.search_entries(device="Pi400")
    assert result["total"] == 1
    assert result["items"][0]["title"] == "MiSTer Image Pack"
    assert result["items"][0]["target_device"] == "Pi400"
    assert search.search_entries(device="MiSTer")["total"] == 0
    assert search.search_entries("Pi400")["total"] == 1
    assert search.search_entries("Pi400", device="Pi400")["total"] == 1


def test_over_15gb_filter_in_search_and_archive(tmp_path, sample_archive):
    _indexed(tmp_path, sample_archive)
    threshold = search.OVER_15GB_BYTES
    with db.session_scope() as conn:
        conn.execute(
            "UPDATE entries SET size_bytes = ? WHERE title = 'AmigaVision 2024'",
            (threshold + 1,),
        )
        conn.execute(
            "UPDATE entries SET size_bytes = ? WHERE title = 'ReDream'",
            (threshold,),
        )
        conn.execute(
            "UPDATE entries SET size_bytes = ? WHERE title = 'MiSTer Image Pack'",
            (20 * 1024**3,),
        )
    result = search.search_entries(over_15gb=True)
    assert result["total"] == 2
    assert result["total_bytes"] == threshold + 1 + 20 * 1024**3
    assert [item["title"] for item in result["items"]] == [
        "AmigaVision 2024",
        "MiSTer Image Pack",
    ]
    archive_result = search.archive_entries(over_15gb=True)
    assert archive_result["total"] == 2
    assert [item["title"] for item in archive_result["items"]] == [
        "AmigaVision 2024",
        "MiSTer Image Pack",
    ]
    assert [section["group"] for section in archive_result["sections"]] == [
        "01_Collections",
        "11_Device_Images",
    ]
    assert search.archive_groups(over_15gb=True) == [
        {
            "group": "01_Collections",
            "platform": "Amiga",
            "entry_count": 1,
            "total_bytes": threshold + 1,
        },
        {
            "group": "11_Device_Images",
            "platform": "MiSTer",
            "entry_count": 1,
            "total_bytes": 20 * 1024**3,
        },
    ]


def test_usb_filter_in_search_and_archive(tmp_path, sample_archive):
    _indexed(tmp_path, sample_archive)
    excluded = search.search_entries(no_usb=True)
    assert excluded["total"] == 1
    assert [item["title"] for item in excluded["items"]] == ["AmigaVision 2024"]
    included = search.search_entries(no_usb=False)
    assert included["total"] == 3
    assert "AmigaVision 2024" not in [item["title"] for item in included["items"]]
    assert search.search_entries("Ami", no_usb=True)["total"] == 1
    assert search.search_entries("Ami", no_usb=False)["total"] == 0
    assert search.search_entries(platform="Dreamcast", no_usb=True)["total"] == 0

    archive_excluded = search.archive_entries(no_usb=True)
    assert archive_excluded["total"] == 1
    assert [item["title"] for item in archive_excluded["items"]] == ["AmigaVision 2024"]
    archive_included = search.archive_entries(no_usb=False)
    assert archive_included["total"] == 3
    assert archive_included["items"][0]["title"] == "ReDream"
    combined = search.archive_entries(group="01_Collections", no_usb=True)
    assert combined["total"] == 1
    assert search.archive_entries(group="01_Collections", no_usb=False)["total"] == 0
    assert search.archive_entries(no_usb=True, limit=1, offset=1)["items"] == []
