# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

from pathlib import Path

import pytest

from app import db, entries, scanner, search, sidecar
from app.config import Settings

PATH = "01_Collections/Amiga/AmigaVision"
VALID = {
    "title": "Valid Title",
    "kind": "collection",
    "platform": "Amiga",
    "packaging": "folder",
    "tags_text": "",
    "notes": "",
    "target_device": "",
    "duplicate_of": "",
    "no_usb": False,
    "needs_extract": False,
}


def _indexed(tmp_path: Path, sample_archive: Path) -> Settings:
    cfg = Settings(archive_root=sample_archive, config_dir=tmp_path / "entries-config")
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(sample_archive) == 4
    return cfg


def test_load_entry_returns_editable_and_readonly_fields(tmp_path, sample_archive):
    _indexed(tmp_path, sample_archive)
    entry = entries.load_entry(sample_archive, PATH)
    assert entry["path"] == PATH
    assert entry["folder_name"] == "AmigaVision"
    assert entry["title"] == "AmigaVision 2024"
    assert entry["kind"] == "collection"
    assert entry["platform"] == "Amiga"
    assert entry["packaging"] == "folder"
    assert entry["tags"] == ["amiga", "aga"]
    assert entry["tags_text"] == "amiga, aga"
    assert entry["no_usb"] is True
    assert entry["needs_extract"] is False
    assert entry["notes"] == "AGA demo pack"
    assert entry["source_url"] == "https://example.org/amigavision.7z"
    assert entry["source_added"] == "2026-12-24"
    assert entry["size_bytes"] == 123456789


def test_update_entry_preserves_unknown_keys_and_refreshes_index(
    tmp_path, sample_archive
):
    cfg = _indexed(tmp_path, sample_archive)
    folder = sample_archive / PATH
    before = sidecar.read_meta(folder)
    result = entries.update_entry(
        cfg.archive_root,
        PATH,
        title="New Archive Title",
        kind="tool",
        platform="Amiga",
        packaging="image",
        tags_text="alpha, Beta, alpha,  two words ",
        notes="Updated notes",
        target_device="MiSTer",
        duplicate_of="01_Collections/Amiga/Other",
        no_usb=False,
        needs_extract=True,
    )
    assert result["title"] == "New Archive Title"
    assert result["kind"] == "tool" and result["packaging"] == "image"
    assert result["tags"] == ["alpha", "Beta", "two words"]
    assert result["no_usb"] is False and result["needs_extract"] is True
    assert result["platform"] == "Amiga" and result["size_bytes"] == 123456789

    meta = sidecar.read_meta(folder)
    assert meta["custom_key"] == "keep me"
    assert meta["schema"] == 1
    assert meta["source"] == before["source"]
    assert meta["title"] == "New Archive Title"
    assert meta["tags"] == ["alpha", "Beta", "two words"]
    assert meta["target_device"] == "MiSTer"
    assert meta["needs_extract"] is True
    assert meta["no_usb"] is False
    assert meta["notes"] == "Updated notes"
    assert meta["platform"] == "Amiga"

    with db.session_scope() as conn:
        row = conn.execute("SELECT * FROM entries WHERE path = ?", (PATH,)).fetchone()
    assert row["title"] == "New Archive Title" and row["kind"] == "tool"
    assert row["no_usb"] == 0 and row["needs_extract"] == 1
    assert search.search_entries("New Archive")["total"] == 1
    assert search.search_entries("2024")["total"] == 0
    assert search.search_entries("updated")["total"] == 1
    assert search.search_entries("alpha")["total"] == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"title": ""},
        {"title": "x" * 201},
        {"title": "bad\x00title"},
        {"kind": "bogus"},
        {"platform": ""},
        {"platform": "../escape"},
        {"platform": "_workbench"},
        {"platform": "bad/name"},
        {"platform": "x" * 151},
        {"packaging": "zip"},
        {"tags_text": "x" * 101},
        {"tags_text": ",".join(f"tag{index}" for index in range(51))},
        {"notes": "x" * 5001},
        {"notes": "bad\x00notes"},
        {"target_device": "x" * 101},
        {"duplicate_of": "x" * 501},
    ],
)
def test_update_entry_rejects_invalid_values_without_writing(
    tmp_path, sample_archive, changes
):
    cfg = _indexed(tmp_path, sample_archive)
    meta_file = sample_archive / PATH / "meta.yaml"
    before = meta_file.read_bytes()
    values = {**VALID, **changes}
    with pytest.raises(entries.EntryValidationError):
        entries.update_entry(cfg.archive_root, PATH, **values)
    assert meta_file.read_bytes() == before
    assert search.search_entries("AmigaVision 2024")["total"] == 1
    assert search.search_entries("Valid Title")["total"] == 0


def test_update_entry_moves_folder_on_platform_change(tmp_path, sample_archive):
    cfg = _indexed(tmp_path, sample_archive)
    result = entries.update_entry(
        cfg.archive_root,
        PATH,
        **{**VALID, "title": "Moved Title", "platform": "Atari ST"},
    )
    new_path = "01_Collections/Atari ST/AmigaVision"
    assert result["path"] == new_path
    assert result["platform"] == "Atari ST"
    assert result["title"] == "Moved Title"
    assert not (sample_archive / PATH).exists()
    folder = sample_archive / new_path
    assert folder.is_dir()
    meta = sidecar.read_meta(folder)
    assert meta["platform"] == "Atari ST"
    assert meta["title"] == "Moved Title"
    assert meta["custom_key"] == "keep me"
    with db.session_scope() as conn:
        rows = conn.execute("SELECT path FROM entries WHERE title = ?", ("Moved Title",)).fetchall()
    assert [row["path"] for row in rows] == [new_path]
    assert search.search_entries("Moved Title")["total"] == 1
    assert search.search_entries("Moved Title", platform="Atari ST")["total"] == 1
    assert search.search_entries("Moved Title", platform="Amiga")["total"] == 0
    assert search.search_entries("AmigaVision 2024")["total"] == 0


def test_update_entry_reuses_existing_target_device_spelling(
    tmp_path, sample_archive
):
    cfg = _indexed(tmp_path, sample_archive)
    with db.session_scope() as conn:
        conn.execute(
            "INSERT INTO entries (path, folder_name, title, target_device) "
            "VALUES ('11_Device_Images/Amiga/First', 'First', 'First', 'The A1200')"
        )
    result = entries.update_entry(
        cfg.archive_root,
        PATH,
        **{**VALID, "target_device": "the-a1200"},
    )
    assert result["target_device"] == "The A1200"
    assert sidecar.read_meta(sample_archive / PATH)["target_device"] == "The A1200"


def test_update_entry_platform_change_does_not_move_direct_group_entry(
    tmp_path, sample_archive
):
    cfg = _indexed(tmp_path, sample_archive)
    folder = sample_archive / "86_3D_Print" / "MiSTer-Console-Case"
    folder.mkdir(parents=True)
    (folder / "meta.yaml").write_text(
        "schema: 1\ntitle: MiSTer Console Case\nkind: model\nplatform: MiSTer\n"
        "packaging: folder\n",
        encoding="utf-8",
    )
    assert scanner.rebuild_index(sample_archive) == 5
    result = entries.update_entry(
        cfg.archive_root,
        "86_3D_Print/MiSTer-Console-Case",
        **{
            **VALID,
            "title": "MiSTer Console Case",
            "kind": "model",
            "platform": "DOS_WIN",
        },
    )
    assert result["path"] == "86_3D_Print/MiSTer-Console-Case"
    assert result["platform"] == "DOS_WIN"
    assert sidecar.read_meta(folder)["platform"] == "DOS_WIN"
    assert not (sample_archive / "86_3D_Print" / "DOS_WIN").exists()


def test_update_entry_platform_change_does_not_move_device_installation(
    tmp_path, sample_archive
):
    cfg = _indexed(tmp_path, sample_archive)
    folder = sample_archive / "12_Device_Installations" / "macOS" / "FS-UAE"
    folder.mkdir(parents=True)
    (folder / "meta.yaml").write_text(
        "schema: 1\ntitle: FS-UAE\nkind: device_installation\nplatform: Amiga\n"
        "target_device: macOS\npackaging: folder\n",
        encoding="utf-8",
    )
    assert scanner.rebuild_index(sample_archive) == 5
    result = entries.update_entry(
        cfg.archive_root,
        "12_Device_Installations/macOS/FS-UAE",
        **{
            **VALID,
            "title": "FS-UAE",
            "kind": "device_installation",
            "platform": "Atari ST",
            "target_device": "macOS",
        },
    )
    assert result["path"] == "12_Device_Installations/macOS/FS-UAE"
    assert result["platform"] == "Atari ST"
    assert sidecar.read_meta(folder)["platform"] == "Atari ST"
    assert (sample_archive / "12_Device_Installations" / "macOS" / "FS-UAE").is_dir()


def test_update_entry_device_installation_requires_group_and_target_device(
    tmp_path, sample_archive
):
    cfg = _indexed(tmp_path, sample_archive)
    with pytest.raises(entries.EntryValidationError, match="12_Device_Installations"):
        entries.update_entry(
            cfg.archive_root, PATH, **{**VALID, "kind": "device_installation"}
        )
    folder = sample_archive / "12_Device_Installations" / "macOS" / "FS-UAE"
    folder.mkdir(parents=True)
    (folder / "meta.yaml").write_text(
        "schema: 1\ntitle: FS-UAE\nkind: device_installation\nplatform: Amiga\n"
        "target_device: macOS\npackaging: folder\n",
        encoding="utf-8",
    )
    with pytest.raises(entries.EntryValidationError, match="target device"):
        entries.update_entry(
            cfg.archive_root,
            "12_Device_Installations/macOS/FS-UAE",
            **{
                **VALID,
                "title": "FS-UAE",
                "kind": "device_installation",
                "platform": "Amiga",
                "target_device": "",
            },
        )


def test_update_entry_platform_change_reuses_existing_spelling(tmp_path, sample_archive):
    cfg = _indexed(tmp_path, sample_archive)
    result = entries.update_entry(
        cfg.archive_root,
        PATH,
        **{**VALID, "platform": "atari st", "title": "Reused Spelling"},
    )
    assert result["platform"] == "atari st"
    again = entries.update_entry(
        cfg.archive_root,
        result["path"],
        **{**VALID, "platform": "Atari ST", "title": "Reused Spelling"},
    )
    assert again["platform"] == "atari st"
    assert again["path"] == "01_Collections/atari st/AmigaVision"


def test_update_entry_platform_conflict_leaves_everything_untouched(tmp_path, sample_archive):
    cfg = _indexed(tmp_path, sample_archive)
    existing = sample_archive / "01_Collections" / "Atari ST" / "AmigaVision"
    existing.mkdir(parents=True)
    (existing / "meta.yaml").write_text("schema: 1\ntitle: Existing\n", encoding="utf-8")
    meta_file = sample_archive / PATH / "meta.yaml"
    before = meta_file.read_bytes()
    with pytest.raises(entries.EntryValidationError, match="target already exists"):
        entries.update_entry(
            cfg.archive_root,
            PATH,
            **{**VALID, "platform": "Atari ST", "title": "Should Not Move"},
        )
    assert meta_file.read_bytes() == before
    assert (sample_archive / PATH).is_dir()
    assert search.search_entries("AmigaVision 2024")["total"] == 1
    assert search.search_entries("Should Not Move")["total"] == 0


def test_update_entry_handles_invalid_paths_and_meta(tmp_path, sample_archive):
    cfg = _indexed(tmp_path, sample_archive)
    with pytest.raises(entries.EntryValidationError):
        entries.load_entry(cfg.archive_root, "../escape")
    with pytest.raises(entries.EntryValidationError):
        entries.load_entry(cfg.archive_root, "01_Collections/Amiga/AmigaVision/disk.hdf")
    with pytest.raises(entries.EntryNotFound):
        entries.load_entry(cfg.archive_root, "01_Collections/Amiga/Missing")

    no_meta = sample_archive / "01_Collections" / "Amiga" / "NoMeta"
    no_meta.mkdir()
    with pytest.raises(entries.EntryNotFound):
        entries.load_entry(cfg.archive_root, "01_Collections/Amiga/NoMeta")

    invalid = sample_archive / "01_Collections" / "Amiga" / "BrokenMeta"
    invalid.mkdir()
    (invalid / "meta.yaml").write_text("title: [broken\n", encoding="utf-8")
    original = (invalid / "meta.yaml").read_text(encoding="utf-8")
    with pytest.raises(entries.EntryValidationError):
        entries.load_entry(cfg.archive_root, "01_Collections/Amiga/BrokenMeta")
    with pytest.raises(entries.EntryValidationError):
        entries.update_entry(
            cfg.archive_root, "01_Collections/Amiga/BrokenMeta", **VALID
        )
    assert (invalid / "meta.yaml").read_text(encoding="utf-8") == original


def test_entry_paths_reject_symlinks(tmp_path, sample_archive):
    cfg = _indexed(tmp_path, sample_archive)
    outside = tmp_path / "outside-entry"
    outside.mkdir()
    (outside / "meta.yaml").write_text(
        "schema: 1\ntitle: Outside\nkind: collection\nplatform: Amiga\n",
        encoding="utf-8",
    )
    link = sample_archive / "01_Collections" / "Amiga" / "LinkedEntry"
    link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(entries.EntryValidationError, match="symlink"):
        entries.load_entry(cfg.archive_root, "01_Collections/Amiga/LinkedEntry")
    with pytest.raises(entries.EntryValidationError, match="symlink"):
        entries.update_entry(
            cfg.archive_root, "01_Collections/Amiga/LinkedEntry", **VALID
        )


def test_merge_target_device_spellings_updates_metadata_and_index(tmp_path):
    root = tmp_path / "archive"
    root.mkdir()
    cfg = Settings(archive_root=root, config_dir=tmp_path / "merge-config")
    db.init_db(cfg.db_path)
    one = root / "01_Collections" / "Amiga" / "One"
    one.mkdir(parents=True)
    (one / "meta.yaml").write_text(
        "schema: 1\ntitle: One\nkind: collection\nplatform: Amiga\n"
        "target_device: mister\ncustom_key: keep me\n",
        encoding="utf-8",
    )
    target = root / "02_Games" / "Dreamcast" / "Two"
    target.mkdir(parents=True)
    (target / "meta.yaml").write_text(
        "schema: 1\ntitle: Two\nkind: game\nplatform: Dreamcast\n"
        "target_device: MiSTer\n",
        encoding="utf-8",
    )
    other = root / "81_Misc_Emulators" / "DOS_WIN" / "Other"
    other.mkdir(parents=True)
    (other / "meta.yaml").write_text(
        "schema: 1\ntitle: Other\nkind: emulator\nplatform: DOS_WIN\n"
        "target_device: Pi400\n",
        encoding="utf-8",
    )
    broken = root / "02_Games" / "PS2" / "Broken"
    broken.mkdir(parents=True)
    (broken / "meta.yaml").write_text("title: [broken\n", encoding="utf-8")
    other_before = (other / "meta.yaml").read_bytes()

    result = entries.merge_target_device_spellings(root, "MiSTer")

    assert result["target"] == "MiSTer"
    assert result["applied"] == [
        {
            "path": "01_Collections/Amiga/One",
            "previous_path": "01_Collections/Amiga/One",
            "previous_device": "mister",
            "device": "MiSTer",
        }
    ]
    assert [item["path"] for item in result["failed"]] == ["02_Games/PS2/Broken"]
    meta = sidecar.read_meta(one)
    assert meta["target_device"] == "MiSTer"
    assert meta["custom_key"] == "keep me"
    assert (other / "meta.yaml").read_bytes() == other_before
    with db.session_scope() as conn:
        row = conn.execute(
            "SELECT target_device FROM entries WHERE path = '01_Collections/Amiga/One'"
        ).fetchone()
    assert row is not None and row["target_device"] == "MiSTer"


def test_merge_target_device_spellings_moves_device_installations(tmp_path):
    root = tmp_path / "archive"
    old = root / "12_Device_Installations" / "my-device" / "FS-UAE"
    old.mkdir(parents=True)
    (old / "meta.yaml").write_text(
        "schema: 1\ntitle: FS-UAE\nkind: device_installation\nplatform: Amiga\n"
        "target_device: my-device\ncustom_key: keep me\n",
        encoding="utf-8",
    )
    cfg = Settings(archive_root=root, config_dir=tmp_path / "merge-config")
    db.init_db(cfg.db_path)
    assert scanner.rebuild_index(root) == 1

    result = entries.merge_target_device_spellings(root, "My Device")

    new = root / "12_Device_Installations" / "My Device" / "FS-UAE"
    assert result["applied"] == [
        {
            "path": "12_Device_Installations/My Device/FS-UAE",
            "previous_path": "12_Device_Installations/my-device/FS-UAE",
            "previous_device": "my-device",
            "device": "My Device",
        }
    ]
    assert result["failed"] == []
    assert not old.exists()
    assert new.is_dir()
    meta = sidecar.read_meta(new)
    assert meta["target_device"] == "My Device"
    assert meta["custom_key"] == "keep me"
    with db.session_scope() as conn:
        rows = conn.execute("SELECT path, target_device FROM entries").fetchall()
    assert [(row["path"], row["target_device"]) for row in rows] == [
        ("12_Device_Installations/My Device/FS-UAE", "My Device")
    ]


def test_merge_target_device_spellings_reports_installation_conflict(tmp_path):
    root = tmp_path / "archive"
    source = root / "12_Device_Installations" / "my-device" / "FS-UAE"
    source.mkdir(parents=True)
    (source / "meta.yaml").write_text(
        "schema: 1\ntitle: Source\nkind: device_installation\nplatform: Amiga\n"
        "target_device: my-device\n",
        encoding="utf-8",
    )
    existing = root / "12_Device_Installations" / "My Device" / "FS-UAE"
    existing.mkdir(parents=True)
    (existing / "meta.yaml").write_text(
        "schema: 1\ntitle: Existing\nkind: device_installation\nplatform: Amiga\n"
        "target_device: My Device\n",
        encoding="utf-8",
    )
    source_before = (source / "meta.yaml").read_bytes()
    existing_before = (existing / "meta.yaml").read_bytes()

    result = entries.merge_target_device_spellings(root, "My Device")

    assert result["applied"] == []
    assert result["failed"] == [
        {
            "path": "12_Device_Installations/my-device/FS-UAE",
            "error": "target already exists: 12_Device_Installations/My Device/FS-UAE",
        }
    ]
    assert source.is_dir() and (source / "meta.yaml").read_bytes() == source_before
    assert (existing / "meta.yaml").read_bytes() == existing_before


def test_set_entry_no_usb_updates_only_flag_and_index(tmp_path, sample_archive):
    cfg = _indexed(tmp_path, sample_archive)
    folder = sample_archive / PATH
    before = sidecar.read_meta(folder)

    result = entries.set_entry_no_usb(cfg.archive_root, PATH, False)
    assert result["no_usb"] is False
    assert result["title"] == before["title"]
    meta = sidecar.read_meta(folder)
    assert meta["no_usb"] is False
    assert meta["usb"] is False
    assert meta["custom_key"] == "keep me"
    assert meta["title"] == before["title"]
    assert meta["source"] == before["source"]
    with db.session_scope() as conn:
        row = conn.execute("SELECT no_usb FROM entries WHERE path = ?", (PATH,)).fetchone()
    assert row["no_usb"] == 0
    assert search.search_entries(no_usb=True)["total"] == 0
    assert search.search_entries(no_usb=False)["total"] == 4

    result = entries.set_entry_no_usb(cfg.archive_root, PATH, True)
    assert result["no_usb"] is True
    assert sidecar.read_meta(folder)["no_usb"] is True
    with db.session_scope() as conn:
        row = conn.execute("SELECT no_usb FROM entries WHERE path = ?", (PATH,)).fetchone()
    assert row["no_usb"] == 1
    assert search.search_entries(no_usb=True)["total"] == 1


def test_set_entry_no_usb_rejects_invalid_and_missing_entries(tmp_path, sample_archive):
    cfg = _indexed(tmp_path, sample_archive)
    with pytest.raises(entries.EntryNotFound):
        entries.set_entry_no_usb(cfg.archive_root, "01_Collections/Amiga/Missing", True)
    with pytest.raises(entries.EntryValidationError):
        entries.set_entry_no_usb(cfg.archive_root, "../escape", True)
    broken = sample_archive / "02_Games" / "PS2" / "Broken"
    with pytest.raises(entries.EntryValidationError):
        entries.set_entry_no_usb(cfg.archive_root, "02_Games/PS2/Broken", True)
    assert (broken / "meta.yaml").read_text(encoding="utf-8") == "title: [broken\n"
