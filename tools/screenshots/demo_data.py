# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Builds a deterministic fictional demo archive for documentation screenshots."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

from app.config import Settings, ensure_dirs
from app.db import init_db, session_scope
from app.scanner import rebuild_index

SCHEMA_VERSION = 1
GUIDE_FILE_NAME = "GETTING_STARTED.txt"
FIXED_GUIDE_ADDED = "2026-12-20T09:15:00Z"

LOGO_COLORS = {
    "amiga": ("A", "#b84a2c"),
    "atarist": ("ST", "#c98a1f"),
    "dreamcast": ("DC", "#1f6fd0"),
    "general": ("G", "#6c6a63"),
    "mister": ("M", "#2f7d5b"),
    "pictures": ("P", "#2e8a99"),
    "podcasts": ("PR", "#a4477a"),
    "snes": ("S", "#6b4bb8"),
    "windows": ("W", "#2573b8"),
    "macos": ("mac", "#3f4652"),
}

PLATFORM_LOGOS = (
    "amiga",
    "atarist",
    "dreamcast",
    "general",
    "mister",
    "pictures",
    "podcasts",
    "snes",
    "windows",
)
DEVICE_LOGOS = ("mister", "macos")


def utc_iso(value: datetime) -> str:
    """Format an aware datetime as an ISO UTC string with a trailing Z."""
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def _ago(now: datetime, **kwargs: float) -> str:
    return utc_iso(now - timedelta(**kwargs))


def _write_file(path: Path, content: int | str) -> None:
    """Write small text or a sparse file with a deterministic reported size."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        path.write_text(content, encoding="utf-8")
        return
    with path.open("wb") as handle:
        handle.write(b"demo-data\n")
        handle.truncate(content)


def _logo_svg(initials: str, color: str) -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" role="img">'
        f'<rect width="64" height="64" rx="14" fill="{color}"/>'
        '<rect x="8" y="8" width="48" height="48" rx="9" fill="none" '
        'stroke="#ffffff" stroke-opacity="0.35" stroke-width="2"/>'
        f'<text x="32" y="41" text-anchor="middle" font-family="sans-serif" '
        f'font-size="{20 if len(initials) > 1 else 26}" font-weight="700" '
        f'fill="#ffffff">{initials}</text></svg>\n'
    )


def _write_logos(settings: Settings) -> None:
    platforms = settings.archive_root / "_logos" / "platforms"
    devices = settings.archive_root / "_logos" / "devices"
    for name in PLATFORM_LOGOS:
        initials, color = LOGO_COLORS[name]
        _write_file(platforms / f"{name}.svg", _logo_svg(initials, color))
    for name in DEVICE_LOGOS:
        initials, color = LOGO_COLORS[name]
        _write_file(devices / f"{name}.svg", _logo_svg(initials, color))


def _write_entry(
    root: Path,
    relative: str,
    *,
    title: str,
    kind: str,
    platform: str,
    packaging: str,
    size_bytes: int,
    source_slug: str,
    added: str,
    tags: list[str],
    notes: str,
    files: list[tuple[str, int | str]],
    target_device: str | None = None,
    needs_extract: bool = False,
    no_usb: bool = False,
    guide: str | None = None,
) -> Path:
    folder = root / relative
    folder.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "title": title,
        "kind": kind,
        "platform": platform,
        "target_device": target_device,
        "packaging": packaging,
        "needs_extract": needs_extract,
        "size_bytes": size_bytes,
        "source": {
            "url": f"https://example.org/downloads/{source_slug}",
            "added": added,
        },
        "tags": tags,
        "no_usb": no_usb,
        "duplicate_of": None,
        "notes": notes,
    }
    if guide is not None:
        meta["getting_started"] = {
            "url": f"https://example.org/guides/{source_slug}/",
            "file": GUIDE_FILE_NAME,
            "added": FIXED_GUIDE_ADDED,
        }
        _write_file(folder / GUIDE_FILE_NAME, guide.rstrip() + "\n")
    for name, content in files:
        _write_file(folder / name, content)
    (folder / "meta.yaml").write_text(
        yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, default_flow_style=False),
        encoding="utf-8",
    )
    return folder


AMIGA_GUIDE = """Amiga Demo Collection 2026
==========================

Boot the menu disk in an Amiga 1200 profile with 8 MB fast RAM.

1. Attach Menu.hdf as DH0 and boot from it.
2. Pick a demo from the selector or open the Demos drawer.
3. Press Escape during a demo to return to the menu.

The Soundtrack drawer contains ProTracker modules that play in the menu.
"""

MISTER_GUIDE = """MiSTer Demo Image
=================

Flash the image to a spare SD card, insert it and wait for the MiSTer menu.

- The image includes demo cores and a small ROM set.
- Network access is optional; all cores work offline.
- Keep the original archive copy unchanged.
"""

STARFALL_GUIDE = """Starfall Quest
==============

Start the game from the cartridge menu and choose New Game.

Controls
--------
Arrows: move
Z: confirm / talk
X: open inventory

The bundled save slot starts in the village of Emberwatch.
"""

WORKBENCH_GUIDE = """Amiga Workbench Installation
============================

Open the emulator installation folder and import the included configuration.

1. Copy the Workbench disk images into the configured drawer.
2. Select the A1200 profile in your emulator.
3. Start the machine and wait for the Workbench desktop.
"""

SAVEGAME_GUIDE = """Savegame Inspector
==================

Point the tool at a PC savegame folder to inspect or back it up.

- Profiles are stored per game.
- Always close the game before restoring a backup.
- The archive copy is read-only and never modified by the tool.
"""


def _write_entries(settings: Settings) -> None:
    local = settings.archive_root
    cloud = settings.cloud_root
    assert cloud is not None

    _write_entry(
        local,
        "01_Collections/Amiga/Amiga Demo Collection",
        title="Amiga Demo Collection 2026",
        kind="collection",
        platform="Amiga",
        packaging="folder",
        size_bytes=734003200,
        source_slug="amiga-demo-collection.7z",
        added="2026-12-20",
        tags=["amiga", "demo", "aga"],
        notes="Curated AGA demos with a bootable menu disk.",
        guide=AMIGA_GUIDE,
        files=[
            ("Menu.hdf", 268435456),
            ("README.txt", "Demo collection with a bootable menu disk.\n"),
            ("Demos/MegaDemo 2026.adf", 901120),
            ("Demos/Pixel Parade.adf", 901120),
            ("Demos/Copper Dreams.adf", 901120),
            ("Screenshots/menu-preview.svg", _logo_svg("A", "#b84a2c")),
            ("Soundtrack/Menu Theme.mod", 123456),
        ],
    )
    _write_entry(
        local,
        "02_Games/Amiga/Cosmic Courier",
        title="Cosmic Courier",
        kind="game",
        platform="Amiga",
        packaging="folder",
        size_bytes=2097152,
        source_slug="cosmic-courier.lha",
        added="2026-12-18",
        tags=["amiga", "arcade", "homebrew"],
        notes="Top-down courier game for AGA chipset.",
        files=[
            ("CosmicCourier.adf", 901120),
            ("ReadMe.txt", "Fictional homebrew game for the demo archive.\n"),
        ],
    )
    _write_entry(
        local,
        "02_Games/Dreamcast/Neon Circuit",
        title="Neon Circuit",
        kind="game",
        platform="Dreamcast",
        packaging="archive",
        needs_extract=True,
        size_bytes=482344960,
        source_slug="neon-circuit.7z",
        added="2026-12-16",
        tags=["dreamcast", "homebrew", "racing"],
        notes="Demo build of a fictional Dreamcast racer.",
        files=[("neon-circuit/README.txt", "Extract before burning a demo disc.\n")],
    )
    _write_entry(
        local,
        "02_Games/SNES/Starfall Quest",
        title="Starfall Quest",
        kind="game",
        platform="SNES",
        packaging="folder",
        size_bytes=4194304,
        source_slug="starfall-quest.zip",
        added="2026-12-15",
        tags=["snes", "homebrew", "rpg"],
        notes="16-bit style role-playing game with a demo scenario.",
        guide=STARFALL_GUIDE,
        files=[
            ("Starfall Quest.sfc", 3145728),
            ("Manual.txt", "Fictional game manual for the demo archive.\n"),
        ],
    )
    _write_entry(
        local,
        "11_Device_Images/MiSTer/MiSTer Demo Image",
        title="MiSTer Demo Image",
        kind="device_image",
        platform="MiSTer",
        target_device="MiSTer",
        packaging="image",
        size_bytes=3221225472,
        source_slug="mister-demo-image.img.xz",
        added="2026-12-14",
        tags=["mister", "fpga", "sd-card"],
        notes="Preconfigured MiSTer SD-card image with demo cores.",
        guide=MISTER_GUIDE,
        files=[
            ("mister-demo.img", 1073741824),
            ("SHA256SUMS.txt", "demo checksum placeholder\n"),
        ],
    )
    _write_entry(
        local,
        "11_Device_Images/MiSTer/Core Image Snapshot",
        title="Core Image Snapshot",
        kind="device_image",
        platform="MiSTer",
        packaging="image",
        size_bytes=536870912,
        source_slug="core-image-snapshot.img",
        added="2026-12-13",
        tags=["mister", "snapshot"],
        notes="Snapshot waiting for a target device assignment.",
        files=[("core-snapshot.img", 536870912)],
    )
    _write_entry(
        local,
        "12_Device_Installations/macOS/Amiga Workbench Installation",
        title="Amiga Workbench Installation",
        kind="device_installation",
        platform="Amiga",
        target_device="macOS",
        packaging="folder",
        size_bytes=1288490188,
        source_slug="amiga-workbench-macos.zip",
        added="2026-12-12",
        tags=["amiga", "emulator", "macos"],
        notes="Configured emulator installation for macOS.",
        guide=WORKBENCH_GUIDE,
        files=[
            ("Workbench.hdf", 134217728),
            ("profiles/A1200-demo.conf", "fast_ram = 8\nchip_ram = 2\n"),
        ],
    )
    _write_entry(
        local,
        "54_Documentation/Amiga/Amiga Hardware Notes",
        title="Amiga Hardware Notes",
        kind="documentation",
        platform="Amiga",
        packaging="folder",
        size_bytes=18874368,
        source_slug="amiga-hardware-notes.pdf",
        added="2026-12-11",
        tags=["amiga", "manual", "hardware"],
        notes="Reference notes for A500 and A1200 revisions.",
        files=[("Amiga Hardware Notes.pdf", 18874368)],
    )
    _write_entry(
        local,
        "56_Retro_Literature/Atari ST/Atari ST Demo Scene Reader",
        title="Atari ST Demo Scene Reader",
        kind="magazine",
        platform="Atari ST",
        packaging="folder",
        size_bytes=52428800,
        source_slug="atari-st-demo-reader.pdf",
        added="2026-12-10",
        tags=["atari-st", "magazine", "demoscene"],
        notes="Fictional retro magazine issue about the Atari ST demo scene.",
        files=[("Demo Scene Reader.pdf", 52428800)],
    )
    _write_entry(
        local,
        "57_Novels/General/The Pixel Pioneers",
        title="The Pixel Pioneers",
        kind="book",
        platform="General",
        packaging="folder",
        size_bytes=2097152,
        source_slug="the-pixel-pioneers.epub",
        added="2026-12-09",
        tags=["novel", "fiction"],
        notes="Fictional novel about a group of home-computer hobbyists.",
        files=[("The Pixel Pioneers.epub", 2097152)],
    )
    _write_entry(
        local,
        "58_Tools/Amiga/DiskMaster Utility",
        title="DiskMaster Utility",
        kind="tool",
        platform="Amiga",
        packaging="folder",
        size_bytes=1572864,
        source_slug="diskmaster-utility.lha",
        added="2026-12-08",
        tags=["amiga", "disk", "utility"],
        notes="Fictional disk-image management tool.",
        files=[("DiskMaster.adf", 901120)],
    )
    _write_entry(
        local,
        "59_Sourcecode/Atari ST/Demo Engine Source",
        title="Demo Engine Source",
        kind="other",
        platform="Atari ST",
        packaging="folder",
        size_bytes=1048576,
        source_slug="demo-engine-source.zip",
        added="2026-12-07",
        tags=["atari-st", "source", "demo"],
        notes="Fictional demo engine source release.",
        files=[("src/main.c", "int main(void) { return 0; }\n")],
    )
    _write_entry(
        local,
        "83_Tools_PC_Games/Savegame Inspector",
        title="Savegame Inspector",
        kind="tool",
        platform="Windows",
        packaging="folder",
        size_bytes=524288000,
        source_slug="savegame-inspector.zip",
        added="2026-12-06",
        tags=["savegame", "utility", "windows"],
        notes="Inspect and back up modern PC savegame folders.",
        guide=SAVEGAME_GUIDE,
        files=[
            ("SavegameInspector.exe", 104857600),
            ("README.txt", "Fictional savegame utility for the demo archive.\n"),
        ],
    )
    _write_entry(
        local,
        "84_PC_Savegames/Windows/Nebula Drift Saves",
        title="Nebula Drift Saves",
        kind="savegame",
        platform="Windows",
        packaging="folder",
        size_bytes=7340032,
        source_slug="nebula-drift-saves.zip",
        added="2026-12-05",
        tags=["savegame", "pc"],
        notes="Demo savegame set for Nebula Drift.",
        files=[("profile/slot-01.sav", 262144), ("profile/slot-02.sav", 262144)],
    )
    _write_entry(
        local,
        "86_3D_Print/MiSTer Case Stand",
        title="MiSTer Case Stand",
        kind="model",
        platform="MiSTer",
        packaging="folder",
        size_bytes=15728640,
        source_slug="mister-case-stand.zip",
        added="2026-12-04",
        tags=["3d-print", "mister", "stand"],
        notes="Printable stand and case for a MiSTer stack.",
        files=[("mister-stand.stl", 8388608), ("print-notes.txt", "Print at 0.2 mm layer height.\n")],
    )
    _write_entry(
        local,
        "91_media/Pictures/Demo Scene Screenshots",
        title="Demo Scene Screenshots",
        kind="photos",
        platform="Pictures",
        packaging="folder",
        size_bytes=9437184,
        source_slug="demo-scene-screenshots.zip",
        added="2026-12-03",
        tags=["screenshots", "demoscene"],
        notes="Captured frames from fictional demo productions.",
        files=[
            ("frame-01.png", 1048576),
            ("frame-02.png", 1048576),
            ("frame-03.png", 1048576),
        ],
    )
    _write_entry(
        local,
        "91_media/Podcasts/Pixel Radio Archive",
        title="Pixel Radio Archive",
        kind="podcast",
        platform="Podcasts",
        packaging="folder",
        size_bytes=251658240,
        source_slug="pixel-radio-archive.zip",
        added="2026-12-02",
        tags=["podcast", "radio"],
        notes="Curated fictional podcast episodes about retro computing.",
        files=[
            ("episode-01.wav", 31457280),
            ("episode-02.wav", 31457280),
            ("shownotes.txt", "Fictional episode notes.\n"),
        ],
    )
    _write_entry(
        local,
        "92_Event_Photos/Fairs/Retro Fair 2026",
        title="Retro Fair 2026",
        kind="photos",
        platform="General",
        packaging="folder",
        size_bytes=188743680,
        source_slug="retro-fair-2026.zip",
        added="2026-12-01",
        tags=["event", "photos", "fair"],
        notes="Photo set from a fictional retro fair.",
        no_usb=True,
        files=[
            ("hall-01.png", 7864320),
            ("hall-02.png", 7864320),
            ("exhibits.png", 7864320),
        ],
    )
    _write_entry(
        local,
        "93_Retro_Toys/Clockwork Robot Collection",
        title="Clockwork Robot Collection",
        kind="collection",
        platform="Clockwork Toys",
        packaging="folder",
        size_bytes=73400320,
        source_slug="clockwork-robot-collection.zip",
        added="2026-11-30",
        tags=["toys", "robots"],
        notes="Photo inventory of a fictional clockwork robot collection.",
        files=[("robot-01.png", 4194304), ("inventory.txt", "Boxed robot, mint condition.\n")],
    )
    _write_entry(
        local,
        "94_Retro_Series/The Clockwork Towers",
        title="The Clockwork Towers",
        kind="collection",
        platform="The Clockwork Towers",
        packaging="folder",
        size_bytes=157286400,
        source_slug="clockwork-towers-fan-pack.zip",
        added="2026-11-29",
        tags=["tv", "fan-collection"],
        notes="Fan archive for the fictional series The Clockwork Towers.",
        files=[("episode-guide.txt", "Fan-made episode guide.\n"), ("theme.wav", 5242880)],
    )

    _write_entry(
        cloud,
        "02_Games/Dreamcast/Cloud Runner",
        title="Cloud Runner",
        kind="game",
        platform="Dreamcast",
        packaging="folder",
        size_bytes=356515840,
        source_slug="cloud-runner.zip",
        added="2026-12-17",
        tags=["dreamcast", "cloud", "homebrew"],
        notes="Fictional Dreamcast platformer kept in the cloud root.",
        files=[("Cloud Runner.cdi", 356515840)],
    )
    _write_entry(
        cloud,
        "56_Retro_Literature/General/Retro Computing Quarterly",
        title="Retro Computing Quarterly",
        kind="magazine",
        platform="General",
        packaging="folder",
        size_bytes=31457280,
        source_slug="retro-computing-quarterly.pdf",
        added="2026-12-19",
        tags=["magazine", "general", "cloud"],
        notes="Fictional cross-platform retro computing magazine.",
        files=[("Issue 01.pdf", 31457280)],
    )


def _write_inbound(settings: Settings, now: datetime) -> None:
    inbound = settings.inbound_dir
    folder = inbound / "Moonlit Racer Update"
    _write_file(folder / "update.zip", 188743680)
    _write_file(folder / "patch-notes.txt", "Demo firmware and track update.\n")
    folder_mtime = (now - timedelta(hours=2, minutes=10)).timestamp()
    for path in (folder / "update.zip", folder / "patch-notes.txt", folder):
        os.utime(path, (folder_mtime, folder_mtime))

    orbit = inbound / "Orbit Demo Pack.zip"
    _write_file(orbit, 96468992)
    orbit_mtime = (now - timedelta(days=1, hours=2)).timestamp()
    os.utime(orbit, (orbit_mtime, orbit_mtime))

    imported = inbound / "tools-inventory-demo.7z"
    _write_file(imported, 4194304)
    imported_mtime = (now - timedelta(days=4, hours=1)).timestamp()
    os.utime(imported, (imported_mtime, imported_mtime))


def _job_item(
    url: str,
    status: str,
    *,
    total_bytes: int = 0,
    completed_bytes: int = 0,
    download_speed: int = 0,
    gid: str | None = None,
    error: str | None = None,
    files: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "url": url,
        "gid": gid,
        "status": status,
        "total_bytes": total_bytes,
        "completed_bytes": completed_bytes,
        "download_speed": download_speed,
        "error": error,
        "files": files or [],
    }


def _insert_job(conn: sqlite3.Connection, **values: Any) -> None:
    columns = ", ".join(values)
    placeholders = ", ".join("?" for _ in values)
    conn.execute(
        f"INSERT INTO jobs ({columns}) VALUES ({placeholders})",
        tuple(values.values()),
    )


def _seed_jobs(settings: Settings, now: datetime) -> None:
    with session_scope() as conn:
        failed_url = "https://example.org/downloads/missing-demo-archive.7z"
        _insert_job(
            conn,
            url=failed_url,
            title="Missing Demo Archive",
            note="",
            guide_url="",
            status="failed",
            gid=None,
            total_bytes=0,
            completed_bytes=0,
            error="aria2 error: HTTP 404 Not Found",
            created_at=_ago(now, hours=3),
            started_at=_ago(now, hours=3, seconds=-5),
            finished_at=_ago(now, hours=3, seconds=-11),
            files="[]",
            category_group=None,
            category_platform=None,
            category_kind=None,
            category_target_device=None,
            category_location="local",
            category_status=None,
            category_path=None,
            category_error=None,
            items=json.dumps([_job_item(failed_url, "failed", error="HTTP 404 Not Found")]),
            hidden_at=None,
        )

        pixel_url = "https://example.org/downloads/pixel-radio-archive-episodes.zip"
        _insert_job(
            conn,
            url=pixel_url,
            title="Pixel Radio Archive Episodes",
            note="Podcast season one",
            guide_url="",
            status="queued",
            gid=None,
            total_bytes=0,
            completed_bytes=0,
            error=None,
            created_at=_ago(now, hours=2, minutes=30),
            started_at=None,
            finished_at=None,
            files="[]",
            category_group=None,
            category_platform=None,
            category_kind=None,
            category_target_device=None,
            category_location="local",
            category_status=None,
            category_path=None,
            category_error=None,
            items=json.dumps([_job_item(pixel_url, "queued")]),
            hidden_at=None,
        )

        starfall_url = "https://example.org/downloads/starfall-quest.zip"
        starfall_files = ["Starfall Quest.zip"]
        _insert_job(
            conn,
            url=starfall_url,
            title="Starfall Quest",
            note="SNES homebrew demo",
            guide_url="",
            status="done",
            gid=None,
            total_bytes=4194304,
            completed_bytes=4194304,
            error=None,
            created_at=_ago(now, hours=2),
            started_at=_ago(now, hours=2, seconds=-10),
            finished_at=_ago(now, hours=1, minutes=55),
            files=json.dumps(starfall_files),
            category_group="02_Games",
            category_platform="SNES",
            category_kind="game",
            category_target_device=None,
            category_location="local",
            category_status="done",
            category_path="02_Games/SNES/Starfall Quest",
            category_error=None,
            items=json.dumps(
                [
                    _job_item(
                        starfall_url,
                        "done",
                        total_bytes=4194304,
                        completed_bytes=4194304,
                        files=starfall_files,
                    )
                ]
            ),
            hidden_at=None,
        )

        moonlit_url = "https://example.org/downloads/moonlit-racer-update.zip"
        moonlit_files = ["Moonlit Racer Update/update.zip"]
        _insert_job(
            conn,
            url=moonlit_url,
            title="Moonlit Racer Update",
            note="Firmware and track update",
            guide_url="",
            status="done",
            gid=None,
            total_bytes=241172480,
            completed_bytes=241172480,
            error=None,
            created_at=_ago(now, minutes=40),
            started_at=_ago(now, minutes=39),
            finished_at=_ago(now, minutes=35),
            files=json.dumps(moonlit_files),
            category_group="02_Games",
            category_platform="Dreamcast",
            category_kind="game",
            category_target_device=None,
            category_location="local",
            category_status="failed",
            category_path=None,
            category_error="Target entry already exists: 02_Games/Dreamcast/Moonlit Racer",
            items=json.dumps(
                [
                    _job_item(
                        moonlit_url,
                        "done",
                        total_bytes=241172480,
                        completed_bytes=241172480,
                        files=moonlit_files,
                    )
                ]
            ),
            hidden_at=None,
        )

        orbit_url = "https://example.org/downloads/orbit-demo-pack.zip"
        orbit_files = ["Orbit Demo Pack.zip"]
        _insert_job(
            conn,
            url=orbit_url,
            title="Orbit Demo Pack",
            note="Dreamcast demo disc image",
            guide_url="",
            status="done",
            gid=None,
            total_bytes=96468992,
            completed_bytes=96468992,
            error=None,
            created_at=_ago(now, minutes=25),
            started_at=_ago(now, minutes=24),
            finished_at=_ago(now, minutes=18),
            files=json.dumps(orbit_files),
            category_group=None,
            category_platform=None,
            category_kind=None,
            category_target_device=None,
            category_location="local",
            category_status=None,
            category_path=None,
            category_error=None,
            items=json.dumps(
                [
                    _job_item(
                        orbit_url,
                        "done",
                        total_bytes=96468992,
                        completed_bytes=96468992,
                        files=orbit_files,
                    )
                ]
            ),
            hidden_at=None,
        )

        fair_urls = [
            f"https://example.org/downloads/retro-fair-2026-part{index}.zip"
            for index in range(1, 4)
        ]
        _insert_job(
            conn,
            url=fair_urls[0],
            title="Retro Fair 2026 Photos",
            note="Three photo archives",
            guide_url="",
            status="queued",
            gid=None,
            total_bytes=0,
            completed_bytes=0,
            error=None,
            created_at=_ago(now, minutes=8),
            started_at=None,
            finished_at=None,
            files="[]",
            category_group="92_Event_Photos",
            category_platform="General",
            category_kind="photos",
            category_target_device=None,
            category_location="local",
            category_status="pending",
            category_path=None,
            category_error=None,
            items=json.dumps([_job_item(url, "queued") for url in fair_urls]),
            hidden_at=None,
        )

        comet_url = "https://example.org/downloads/comet-racer-demo.7z"
        comet_total = 734003200
        comet_completed = 301989888
        _insert_job(
            conn,
            url=comet_url,
            title="Comet Racer Demo Pack",
            note="Linux and Windows builds",
            guide_url="",
            status="running",
            gid=None,
            total_bytes=comet_total,
            completed_bytes=comet_completed,
            error=None,
            created_at=_ago(now, minutes=4, seconds=30),
            started_at=_ago(now, minutes=4, seconds=20),
            finished_at=None,
            files=json.dumps(["Comet Racer Demo Pack.7z"]),
            category_group=None,
            category_platform=None,
            category_kind=None,
            category_target_device=None,
            category_location="local",
            category_status=None,
            category_path=None,
            category_error=None,
            items=json.dumps(
                [
                    _job_item(
                        comet_url,
                        "running",
                        total_bytes=comet_total,
                        completed_bytes=comet_completed,
                        download_speed=2411724,
                    )
                ]
            ),
            hidden_at=None,
        )


def _write_backup(settings: Settings, now: datetime) -> None:
    backup_day = (now - timedelta(days=1)).astimezone(timezone.utc).strftime("%Y%m%d")
    target = settings.backup_dir / f"archive-{backup_day}-003000.db"
    source = sqlite3.connect(settings.db_path)
    destination = sqlite3.connect(target)
    try:
        with destination:
            source.backup(destination)
    finally:
        destination.close()
        source.close()


def build_demo_environment(
    work_dir: Path, *, now: datetime | None = None
) -> Settings:
    """Create a clean fictional archive, cloud root, config and backup directory."""
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    current = current.astimezone(timezone.utc).replace(microsecond=0)
    for name in ("archive", "cloud", "config", "backup"):
        target = work / name
        if target.is_symlink() or (target.exists() and not target.is_dir()):
            raise RuntimeError(f"demo path is not a directory: {target}")
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)

    settings = Settings(
        archive_root=work / "archive",
        cloud_root=work / "cloud",
        config_dir=work / "config",
        backup_dir=work / "backup",
        backup_keep=7,
        tz="UTC",
        log_level="WARNING",
        app_commit="demo",
        app_build_time="",
        aria2_rpc_url="http://aria2.invalid:6800/jsonrpc",
    )
    ensure_dirs(settings)
    _write_logos(settings)
    _write_entries(settings)
    _write_inbound(settings, current)
    init_db(settings.db_path)
    rebuild_index(settings)
    _seed_jobs(settings, current)
    _write_backup(settings, current)
    return settings
