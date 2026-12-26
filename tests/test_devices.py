# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

import pytest

from app import devices

DEVICES_YAML = """devices:
  - name: MiSTer
    aliases: [mister]
  - name: Pi400
    aliases: [pi400, pi 400]
  - name: The A1200
    aliases: [thea1200, a1200]
"""


def _catalog(tmp_path, content: str = DEVICES_YAML):
    config_dir = tmp_path / "config"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "devices.yaml").write_text(content, encoding="utf-8")
    return devices.load_devices(config_dir)


def test_load_devices_parses_names_and_aliases(tmp_path):
    catalog = _catalog(tmp_path)
    assert devices.device_names(catalog) == ["MiSTer", "Pi400", "The A1200"]
    assert catalog.match_exact(" mister ") == "MiSTer"
    assert catalog.match_exact("PiMiga") is None
    assert catalog.match_anywhere("PiMiga 3 on Pi400") == "Pi400"
    assert catalog.match_anywhere("The A1200 FW update") == "The A1200"


def test_derive_device_for_path_folder_entry_name_and_url(tmp_path):
    catalog = _catalog(tmp_path)
    assert (
        devices.derive_device(
            catalog,
            relative_path="11_Device_Images/MiSTer/AMiNIMiga_v202F_MiSTer_Ed",
            entry_name="AMiNIMiga_v202F_MiSTer_Ed",
            title="AMiNIMiga_v202F_MiSTer_Ed",
        )
        == "MiSTer"
    )
    assert (
        devices.derive_device(
            catalog,
            relative_path="11_Device_Images/Pi400/PiMiga 3",
            entry_name="PiMiga 3",
            title="PiMiga 3",
        )
        == "Pi400"
    )
    assert (
        devices.derive_device(
            catalog,
            relative_path="11_Device_Images/Amiga/theA1200-fw-upgrade-v1.0.5",
            entry_name="theA1200-fw-upgrade-v1.0.5",
            title="FW update",
        )
        == "The A1200"
    )
    assert (
        devices.derive_device(
            catalog,
            relative_path="11_Device_Images/Amiga/update",
            entry_name="update",
            title="Firmware",
            source_url="https://dl.example.org/firmware/thea1200/update.zip",
        )
        == "The A1200"
    )
    assert (
        devices.derive_device(
            catalog,
            relative_path="11_Device_Images/MiSTer/PiMiga 3",
            entry_name="PiMiga 3",
            title="PiMiga 3 on Pi400",
        )
        == "MiSTer"
    )
    assert (
        devices.derive_device(
            catalog,
            relative_path="11_Device_Images/Amiga/unknown",
            entry_name="unknown",
            title="Unknown image",
            source_url="https://example.org/unknown.zip",
        )
        is None
    )


def test_canonical_device_reuses_configured_spelling(tmp_path):
    catalog = _catalog(tmp_path)
    assert devices.canonical_device(catalog, " mister ") == "MiSTer"
    assert devices.canonical_device(catalog, "Custom Device ") == "Custom Device"
    assert devices.canonical_device(catalog, "   ") is None


def test_missing_and_malformed_config_yield_empty_catalog(tmp_path):
    assert devices.load_devices(tmp_path / "missing") == devices.DeviceCatalog()
    for content in ("devices: [", "- a\n- b\n", "devices: nope\n", "text\n", ""):
        catalog = _catalog(tmp_path, content)
        assert catalog == devices.DeviceCatalog()


def test_load_devices_report_exposes_status_and_issues(tmp_path):
    missing = devices.load_devices_report(tmp_path / "missing")
    assert missing.status == "missing"
    assert missing.catalog == devices.DeviceCatalog()
    assert missing.issues == ()

    config_dir = tmp_path / "report"
    config_dir.mkdir()
    (config_dir / "devices.yaml").write_text("devices: [", encoding="utf-8")
    invalid = devices.load_devices_report(config_dir)
    assert invalid.status == "invalid"
    assert invalid.catalog == devices.DeviceCatalog()
    assert len(invalid.issues) == 1
    assert "cannot load device config" in invalid.issues[0]

    (config_dir / "devices.yaml").write_text(
        "devices:\n  - name: MiSTer\n    aliases: [mister, fpga]\n"
        "  - not-a-mapping\n",
        encoding="utf-8",
    )
    partial = devices.load_devices_report(config_dir)
    assert partial.status == "invalid"
    assert devices.device_names(partial.catalog) == ["MiSTer"]
    assert partial.catalog.devices[0].aliases == ("fpga",)
    assert partial.issues == (f"device config {config_dir / 'devices.yaml'}: entry 2 is not a mapping",)


def test_invalid_entries_and_aliases_are_skipped(tmp_path):
    content = """devices:
  - not-a-mapping
  - name: ""
  - name: "Bad\\nName"
  - name: MiSTer
    aliases: [mister, "", 5, mister]
  - name: mister
  - name: Pi400
    aliases: nope
"""
    catalog = _catalog(tmp_path, content)
    assert devices.device_names(catalog) == ["MiSTer", "Pi400"]
    assert catalog.match_exact("mister") == "MiSTer"
    assert catalog.match_exact("pi400") == "Pi400"


def test_symlinked_config_is_ignored(tmp_path):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    outside = tmp_path / "outside.yaml"
    outside.write_text(DEVICES_YAML, encoding="utf-8")
    (config_dir / "devices.yaml").symlink_to(outside)
    assert devices.load_devices(config_dir) == devices.DeviceCatalog()


@pytest.mark.parametrize("value", ["x" * 101])
def test_device_names_are_limited(tmp_path, value):
    catalog = _catalog(tmp_path, f"devices:\n  - name: {value}\n")
    assert devices.device_names(catalog) == []
