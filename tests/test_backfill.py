# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

from pathlib import Path

from app import backfill, db, scanner, search, sidecar
from app.config import Settings

DEVICES_YAML = """devices:
  - name: MiSTer
    aliases: [mister]
  - name: Pi400
    aliases: [pi400, pi 400]
  - name: The A1200
    aliases: [thea1200, a1200]
"""


def _settings(tmp_path: Path, sample_archive: Path) -> Settings:
    cfg = Settings(archive_root=sample_archive, config_dir=tmp_path / "config")
    cfg.config_dir.mkdir(parents=True, exist_ok=True)
    (cfg.config_dir / "devices.yaml").write_text(DEVICES_YAML, encoding="utf-8")
    return cfg


def _write_entry(sample_archive: Path, relative: str, meta: str) -> Path:
    folder = sample_archive / relative
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "meta.yaml").write_text(meta, encoding="utf-8")
    return folder


def test_preview_does_not_write_and_apply_uses_explicit_assignments(
    tmp_path, sample_archive
):
    cfg = _settings(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    a1200 = _write_entry(
        sample_archive,
        "11_Device_Images/Amiga/theA1200-fw-upgrade-v1.0.5",
        """schema: 1
title: The A1200 FW update 1.0.5
kind: device_image
platform: Amiga
target_device: null
source:
  url: https://dl.example.org/firmware/thea1200/theA1200-fw-upgrade-v1.0.5.zip
custom_key: keep me
""",
    )
    already = _write_entry(
        sample_archive,
        "11_Device_Images/MiSTer/AlreadySet",
        "schema: 1\ntitle: Already Set\nkind: device_image\nplatform: Amiga\n"
        "target_device: Custom Device\n",
    )
    unknown = _write_entry(
        sample_archive,
        "11_Device_Images/Amiga/Unknown",
        "schema: 1\ntitle: Unknown Image\nkind: device_image\nplatform: Amiga\n",
    )
    package = sample_archive / "11_Device_Images" / "MiSTer" / "ImagePack"
    before = {
        path: (path / "meta.yaml").read_bytes()
        for path in (a1200, already, unknown, package)
    }

    preview = backfill.preview_device_backfill(cfg)
    assert preview["available"] is True
    assert [item["path"] for item in preview["errors"]] == ["02_Games/PS2/Broken"]
    suggested = {item["path"]: item["device"] for item in preview["suggestions"]}
    assert suggested == {
        "11_Device_Images/Amiga/theA1200-fw-upgrade-v1.0.5": "The A1200",
        "11_Device_Images/MiSTer/ImagePack": "MiSTer",
    }
    assert [item["path"] for item in preview["unmatched"]] == [
        "11_Device_Images/Amiga/Unknown"
    ]
    for path, content in before.items():
        assert (path / "meta.yaml").read_bytes() == content

    result = backfill.apply_device_backfill(
        cfg,
        [
            {
                "path": "11_Device_Images/Amiga/theA1200-fw-upgrade-v1.0.5",
                "device": "a1200",
            },
            {"path": "11_Device_Images/MiSTer/ImagePack", "device": "MiSTer"},
            {"path": "11_Device_Images/Amiga/Unknown", "device": "Pi 400"},
            {"path": "11_Device_Images/MiSTer/AlreadySet", "device": "MiSTer"},
            {"path": "11_Device_Images/Amiga/Unknown", "device": "  "},
        ],
    )
    assert result["available"] is True
    assert result["failed"] == []
    assert result["skipped"] == [
        {
            "path": "11_Device_Images/MiSTer/AlreadySet",
            "reason": "metadata changed",
        }
    ]
    assert {item["path"]: item["device"] for item in result["applied"]} == {
        "11_Device_Images/Amiga/theA1200-fw-upgrade-v1.0.5": "The A1200",
        "11_Device_Images/MiSTer/ImagePack": "MiSTer",
        "11_Device_Images/Amiga/Unknown": "Pi400",
    }
    assert sidecar.read_meta(a1200)["target_device"] == "The A1200"
    assert sidecar.read_meta(a1200)["custom_key"] == "keep me"
    assert sidecar.read_meta(package)["target_device"] == "MiSTer"
    assert sidecar.read_meta(unknown)["target_device"] == "Pi400"
    assert (already / "meta.yaml").read_bytes() == before[already]

    assert search.search_entries(device="MiSTer")["items"][0]["path"] == (
        "11_Device_Images/MiSTer/ImagePack"
    )
    assert search.search_entries(device="The A1200")["items"][0]["path"] == (
        "11_Device_Images/Amiga/theA1200-fw-upgrade-v1.0.5"
    )
    assert search.search_entries(device="Pi400")["items"][0]["path"] == (
        "11_Device_Images/Amiga/Unknown"
    )
    assert search.search_entries("The A1200")["total"] == 1

    again = backfill.preview_device_backfill(cfg)
    assert again["suggestions"] == []
    assert again["unmatched"] == []
    assert backfill.apply_device_backfill(cfg, [])["applied"] == []


def test_preview_reports_malformed_meta_and_missing_config(tmp_path, sample_archive):
    cfg = Settings(archive_root=sample_archive, config_dir=tmp_path / "no-config")
    db.init_db(cfg.db_path)
    broken = _write_entry(
        sample_archive,
        "11_Device_Images/Amiga/Broken",
        "title: [broken\n",
    )
    preview = backfill.preview_device_backfill(cfg)
    assert preview["suggestions"] == []
    assert [item["path"] for item in preview["unmatched"]] == [
        "11_Device_Images/MiSTer/ImagePack"
    ]
    assert len(preview["errors"]) == 2
    assert "02_Games/PS2/Broken" in [item["path"] for item in preview["errors"]]
    assert "11_Device_Images/Amiga/Broken" in [item["path"] for item in preview["errors"]]
    assert (broken / "meta.yaml").read_text(encoding="utf-8") == "title: [broken\n"


def test_preview_and_apply_use_fallback_devices_without_config(
    tmp_path, sample_archive
):
    cfg = Settings(archive_root=sample_archive, config_dir=tmp_path / "no-config")
    db.init_db(cfg.db_path)
    package = sample_archive / "11_Device_Images" / "MiSTer" / "ImagePack"
    package_rel = "11_Device_Images/MiSTer/ImagePack"

    without_fallback = backfill.preview_device_backfill(cfg)
    assert [item["path"] for item in without_fallback["unmatched"]] == [package_rel]
    with_fallback = backfill.preview_device_backfill(cfg, ["MiSTer"])
    assert {item["path"]: item["device"] for item in with_fallback["suggestions"]} == {
        package_rel: "MiSTer"
    }

    result = backfill.apply_device_backfill(
        cfg, [{"path": package_rel, "device": "mister"}], ["MiSTer"]
    )
    assert result["applied"] == [{"path": package_rel, "device": "MiSTer"}]
    assert sidecar.read_meta(package)["target_device"] == "MiSTer"


def test_apply_continues_after_meta_write_failure(
    tmp_path, sample_archive, monkeypatch
):
    cfg = _settings(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    a1200 = _write_entry(
        sample_archive,
        "11_Device_Images/Amiga/theA1200-fw-upgrade-v1.0.5",
        "schema: 1\ntitle: The A1200\nkind: device_image\nplatform: Amiga\n",
    )
    package = sample_archive / "11_Device_Images" / "MiSTer" / "ImagePack"
    real_update = backfill.update_meta

    def fail_package(folder, fields):
        if folder == package:
            raise sidecar.SidecarError("disk full")
        return real_update(folder, fields)

    monkeypatch.setattr(backfill, "update_meta", fail_package)
    result = backfill.apply_device_backfill(
        cfg,
        [
            {
                "path": "11_Device_Images/Amiga/theA1200-fw-upgrade-v1.0.5",
                "device": "The A1200",
            },
            {"path": "11_Device_Images/MiSTer/ImagePack", "device": "MiSTer"},
        ],
    )
    assert [item["path"] for item in result["applied"]] == [
        "11_Device_Images/Amiga/theA1200-fw-upgrade-v1.0.5"
    ]
    failed = [
        item["path"]
        for item in result["failed"]
        if item["path"].startswith("11_Device_Images/")
    ]
    assert failed == ["11_Device_Images/MiSTer/ImagePack"]
    assert sidecar.read_meta(a1200)["target_device"] == "The A1200"
    assert "target_device" not in (sidecar.read_meta(package) or {})


def test_backfill_reports_unavailable_archive_root(tmp_path):
    cfg = Settings(archive_root=tmp_path / "missing", config_dir=tmp_path / "config")
    db.init_db(cfg.db_path)
    preview = backfill.preview_device_backfill(cfg)
    assert preview == {
        "available": False,
        "suggestions": [],
        "unmatched": [],
        "errors": [],
    }
    applied = backfill.apply_device_backfill(
        cfg, [{"path": "11_Device_Images/MiSTer/ImagePack", "device": "MiSTer"}]
    )
    assert applied["available"] is False and applied["applied"] == []
    assert scanner.rebuild_index(cfg.archive_root) is None


def test_apply_reports_invalid_device_and_path_assignments(tmp_path, sample_archive):
    cfg = _settings(tmp_path, sample_archive)
    db.init_db(cfg.db_path)
    unknown = _write_entry(
        sample_archive,
        "11_Device_Images/Amiga/Unknown",
        "schema: 1\ntitle: Unknown Image\nkind: device_image\nplatform: Amiga\n",
    )
    result = backfill.apply_device_backfill(
        cfg,
        [
            {"path": "11_Device_Images/Amiga/Unknown", "device": "x" * 101},
            {"path": "../../outside", "device": "MiSTer"},
            {"path": "01_Collections/Amiga/AmigaVision", "device": "MiSTer"},
        ],
    )
    assert result["applied"] == []
    assert [item["path"] for item in result["failed"]] == [
        "11_Device_Images/Amiga/Unknown",
        "../../outside",
    ]
    assert result["skipped"] == [
        {"path": "01_Collections/Amiga/AmigaVision", "reason": "metadata changed"}
    ]
    assert "target_device" not in (sidecar.read_meta(unknown) or {})
