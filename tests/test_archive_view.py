# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

from app import archive_view


def test_group_info_maps_codes_names_icons_and_families():
    collections = archive_view.group_info("01_Collections")
    assert collections["group"] == "01_Collections"
    assert collections["code"] == "01"
    assert collections["name"] == "Collections"
    assert collections["icon"] == "collection"
    assert collections["key"] == "0x"
    assert collections["title"] == "Groups 01–09"

    device_images = archive_view.group_info("11_Device_Images")
    assert device_images["code"] == "11"
    assert device_images["name"] == "Device Images"
    assert device_images["icon"] == "device"
    assert device_images["key"] == "1x"
    assert device_images["title"] == "Groups 10–19"

    print_group = archive_view.group_info("86_3D_Print")
    assert print_group["code"] == "86"
    assert print_group["name"] == "3D Print"
    assert print_group["icon"] == "print"
    assert print_group["key"] == "8x"

    cheats = archive_view.group_info("55_Cheats")
    assert cheats["code"] == "55"
    assert cheats["name"] == "Cheats"
    assert cheats["icon"] == "cheats"
    assert cheats["key"] == "5x"
    assert cheats["title"] == "Groups 50–59"

    literature = archive_view.group_info("56_Retro_Literature")
    assert literature["code"] == "56"
    assert literature["name"] == "Retro Literature"
    assert literature["icon"] == "literature"
    assert literature["key"] == "5x"

    novels = archive_view.group_info("57_Novels")
    assert novels["code"] == "57"
    assert novels["name"] == "Novels"
    assert novels["icon"] == "novels"
    assert novels["key"] == "5x"

    tools = archive_view.group_info("58_Tools")
    assert tools["code"] == "58"
    assert tools["name"] == "Tools"
    assert tools["icon"] == "tools"
    assert tools["key"] == "5x"

    sourcecode = archive_view.group_info("59_Sourcecode")
    assert sourcecode["code"] == "59"
    assert sourcecode["name"] == "Sourcecode"
    assert sourcecode["icon"] == "documentation"
    assert sourcecode["key"] == "5x"

    toys = archive_view.group_info("93_Retro_Toys")
    assert toys["code"] == "93"
    assert toys["name"] == "Retro Toys"
    assert toys["icon"] == "toys"
    assert toys["key"] == "9x"
    assert toys["title"] == "Groups 90–99"

    series = archive_view.group_info("94_Retro_Series")
    assert series["code"] == "94"
    assert series["name"] == "Retro Series"
    assert series["icon"] == "media"
    assert series["key"] == "9x"
    assert series["title"] == "Groups 90–99"

    device_installations = archive_view.group_info("12_Device_Installations")
    assert device_installations["code"] == "12"
    assert device_installations["name"] == "Device Installations"
    assert device_installations["icon"] == "device"
    assert device_installations["key"] == "1x"

    device_packs = archive_view.group_info("13_Device_Packs")
    assert device_packs["code"] == "13"
    assert device_packs["name"] == "Device Packs"
    assert device_packs["icon"] == "device_pack"
    assert device_packs["key"] == "1x"
    assert device_packs["title"] == "Groups 10–19"

    unknown = archive_view.group_info("99_Extra")
    assert unknown["code"] == "99"
    assert unknown["name"] == "Extra"
    assert unknown["icon"] == "fallback"
    assert unknown["key"] == "9x"

    custom = archive_view.group_info("Custom_Group")
    assert custom["code"] == ""
    assert custom["name"] == "Custom Group"
    assert custom["icon"] == "fallback"
    assert custom["key"] == "other"

    root = archive_view.group_info("")
    assert root["code"] == ""
    assert root["name"] == "Root"
    assert root["icon"] == "fallback"
    assert root["key"] == "other"


def test_build_group_choices_groups_readable_taxonomy_options():
    families = archive_view.build_group_choices(
        ["01_Collections", "02_Games", "11_Device_Images", "51_BBS"]
    )
    assert [family["key"] for family in families] == ["0x", "1x", "5x"]
    assert families[0]["title"] == "Groups 01–09"
    assert [group["value"] for group in families[0]["groups"]] == [
        "01_Collections",
        "02_Games",
    ]
    assert families[0]["groups"][0]["code"] == "01"
    assert families[0]["groups"][0]["name"] == "Collections"
    assert families[1]["groups"][0]["value"] == "11_Device_Images"
    assert families[2]["groups"][0]["code"] == "51"


def test_build_group_overview_nests_platforms_and_totals():
    rows = [
        {
            "group": "01_Collections",
            "platform": "Amiga",
            "entry_count": 2,
            "total_bytes": 300,
        },
        {
            "group": "01_Collections",
            "platform": "Atari ST",
            "entry_count": 1,
            "total_bytes": 50,
        },
        {
            "group": "02_Games",
            "platform": "Dreamcast",
            "entry_count": 1,
            "total_bytes": 100,
        },
        {
            "group": "11_Device_Images",
            "platform": "MiSTer",
            "entry_count": 1,
            "total_bytes": 10,
        },
        {
            "group": "51_BBS",
            "platform": "Windows",
            "entry_count": 1,
            "total_bytes": 20,
        },
        {
            "group": "81_Misc_Emulators",
            "platform": "DOS_WIN",
            "entry_count": 1,
            "total_bytes": 30,
        },
        {
            "group": "99_Extra",
            "platform": "Platform",
            "entry_count": 1,
            "total_bytes": 40,
        },
        {
            "group": "",
            "platform": "",
            "entry_count": 1,
            "total_bytes": 5,
        },
    ]

    families = archive_view.build_group_overview(rows)

    assert [family["key"] for family in families] == [
        "0x",
        "1x",
        "5x",
        "8x",
        "9x",
        "other",
    ]
    assert [
        (family["entry_count"], family["total_bytes"]) for family in families
    ] == [
        (4, 450),
        (1, 10),
        (1, 20),
        (1, 30),
        (1, 40),
        (1, 5),
    ]
    assert [group["group"] for group in families[0]["groups"]] == [
        "01_Collections",
        "02_Games",
    ]
    collections = families[0]["groups"][0]
    assert collections["entry_count"] == 3
    assert collections["total_bytes"] == 350
    assert collections["platforms"] == [
        {
            "platform": "Amiga",
            "entry_count": 2,
            "total_bytes": 300,
            "anchor": archive_view.platform_anchor("01_Collections", "Amiga"),
            "first_offset": 0,
        },
        {
            "platform": "Atari ST",
            "entry_count": 1,
            "total_bytes": 50,
            "anchor": archive_view.platform_anchor("01_Collections", "Atari ST"),
            "first_offset": 2,
        },
    ]
    assert families[0]["groups"][1]["platforms"][0]["first_offset"] == 0
    assert families[-1]["groups"][0]["name"] == "Root"


def test_platform_anchor_is_stable_and_safe():
    first = archive_view.platform_anchor("01_Collections", "Atari ST")
    again = archive_view.platform_anchor("01_Collections", "Atari ST")
    assert first == again
    assert first.startswith("platform-")
    assert first.removeprefix("platform-").isalnum()
    assert first != archive_view.platform_anchor("01_Collections", "Amiga")
    assert first != archive_view.platform_anchor("02_Games", "Atari ST")


def test_build_entry_families_nests_groups_and_platform_sections():
    sections = [
        {
            "group": "01_Collections",
            "platform": "Amiga",
            "items": [{"title": "AmigaVision"}],
        },
        {
            "group": "01_Collections",
            "platform": "Atari ST",
            "items": [{"title": "Atari Demo"}],
        },
        {
            "group": "11_Device_Images",
            "platform": "MiSTer",
            "items": [{"title": "MiSTer Image"}],
        },
        {
            "group": "51_BBS",
            "platform": "Windows",
            "items": [{"title": "PCBoard"}],
        },
    ]

    families = archive_view.build_entry_families(sections)

    assert [family["key"] for family in families] == ["0x", "1x", "5x"]
    collections = families[0]["groups"][0]
    assert collections["name"] == "Collections"
    assert [platform["platform"] for platform in collections["platforms"]] == [
        "Amiga",
        "Atari ST",
    ]
    assert collections["platforms"][0]["items"] == [{"title": "AmigaVision"}]
    assert collections["platforms"][1]["anchor"] == archive_view.platform_anchor(
        "01_Collections", "Atari ST"
    )
    assert families[2]["groups"][0]["icon"] == "bbs"
