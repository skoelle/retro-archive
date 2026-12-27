# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app import db, logos
from app.config import Settings
from app.main import create_app


def _write_logo(root: Path, kind: str, name: str, data: bytes = b"<svg/>") -> Path:
    path = root / logos.LOGOS_DIR_NAME / kind / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_normalize_name_ignores_case_spaces_and_punctuation():
    assert logos.normalize_name(" Atari ST! ") == "atarist"
    assert logos.normalize_name("DOS_WIN") == "doswin"
    assert logos.normalize_name("") == ""
    assert logos.normalize_name(None) == ""  # type: ignore[arg-type]


def test_load_logos_matches_normalized_names_and_prefers_svg(tmp_path):
    _write_logo(tmp_path, "platforms", "Atari ST.png", b"png")
    svg = _write_logo(tmp_path, "platforms", "atari-st.svg", b"<svg/>")

    catalog = logos.load_logos(tmp_path)

    assert catalog.platform_url("Atari ST") == "/logos/platform/atarist"
    assert catalog.platform_url("atarist") == "/logos/platform/atarist"
    assert catalog.platform_url("Atari") is None
    logo = catalog.lookup("platform", "ATARI-ST")
    assert logo is not None
    assert logo.path == svg and logo.media_type == "image/svg+xml"
    assert catalog.lookup("other", "atarist") is None


def test_format_priority_and_jpeg_media_type(tmp_path):
    _write_logo(tmp_path, "platforms", "amiga.jpg", b"jpg")
    png = _write_logo(tmp_path, "platforms", "amiga.png", b"png")
    _write_logo(tmp_path, "platforms", "dreamcast.jpeg", b"jpeg")

    catalog = logos.load_logos(tmp_path)

    amiga = catalog.lookup("platform", "amiga")
    assert amiga is not None and amiga.path == png and amiga.media_type == "image/png"
    dreamcast = catalog.lookup("platform", "dreamcast")
    assert dreamcast is not None and dreamcast.media_type == "image/jpeg"


def test_device_logo_matches_normalized_direct_name(tmp_path):
    a1200 = _write_logo(tmp_path, "devices", "The A1200.webp", b"webp")
    direct_logo = _write_logo(tmp_path, "devices", "Pi400.png", b"png")
    catalog = logos.load_logos(tmp_path)

    assert catalog.device_url("The A1200") == "/logos/device/thea1200"
    assert catalog.device_url("the-a1200") == "/logos/device/thea1200"
    assert catalog.device_url("a1200") is None
    for name in ("The A1200", "the-a1200"):
        logo = catalog.lookup("device", name)
        assert logo is not None and logo.path == a1200
    direct = catalog.lookup("device", "pi 400")
    assert direct is not None and direct.path == direct_logo


def test_load_logos_ignores_symlinks_ignored_names_and_non_files(tmp_path):
    outside = tmp_path / "outside.svg"
    outside.write_bytes(b"secret")
    directory = tmp_path / logos.LOGOS_DIR_NAME / "platforms"
    directory.mkdir(parents=True)
    (directory / "amiga.svg").symlink_to(outside)
    (directory / ".hidden.svg").write_bytes(b"hidden")
    (directory / "_hidden.svg").write_bytes(b"hidden")
    (directory / "folder.svg").mkdir()
    (directory / "notes.txt").write_text("not a logo", encoding="utf-8")

    catalog = logos.load_logos(tmp_path)

    assert catalog.platform_url("amiga") is None
    assert catalog.lookup("platform", ".hidden") is None
    assert catalog.lookup("platform", "_hidden") is None
    assert catalog.lookup("platform", "folder") is None


def test_load_logos_ignores_symlinked_or_non_directory_logo_dirs(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "amiga.svg").write_bytes(b"<svg/>")
    (archive / logos.LOGOS_DIR_NAME).mkdir()
    (archive / logos.LOGOS_DIR_NAME / "platforms").symlink_to(
        outside, target_is_directory=True
    )

    assert logos.load_logos(archive).platform_url("amiga") is None

    other = tmp_path / "other"
    (other / logos.LOGOS_DIR_NAME).mkdir(parents=True)
    (other / logos.LOGOS_DIR_NAME / "platforms").write_text("not a dir", encoding="utf-8")

    assert logos.load_logos(other) == logos.LogoCatalog()


def test_load_logos_missing_root_returns_empty_catalog(tmp_path):
    assert logos.load_logos(tmp_path / "missing") == logos.LogoCatalog()


def test_load_logos_prefers_cloud_and_falls_back_to_local(tmp_path):
    local = tmp_path / "local"
    cloud = tmp_path / "cloud"
    _write_logo(local, "platforms", "Amiga.svg", b"<svg>local</svg>")
    cloud_amiga = _write_logo(cloud, "platforms", "amiga.png", b"cloud")
    cloud_dreamcast = _write_logo(cloud, "platforms", "dreamcast.svg", b"<svg>cloud</svg>")
    local_device = _write_logo(local, "devices", "MiSTer.svg", b"<svg>device</svg>")

    catalog = logos.load_logos(local, cloud)

    assert catalog.lookup("platform", "Amiga").path == cloud_amiga
    assert catalog.lookup("platform", "dreamcast").path == cloud_dreamcast
    assert catalog.lookup("device", "mister").path == local_device


def test_load_logos_handles_missing_cloud_root_with_local_fallback(tmp_path):
    local = tmp_path / "local"
    local_logo = _write_logo(local, "platforms", "Atari ST.svg", b"<svg/>")

    catalog = logos.load_logos(local, tmp_path / "missing-cloud")

    assert catalog.lookup("platform", "Atari ST").path == local_logo


def test_load_logos_cloud_root_only_and_local_fallback_when_cloud_missing_logo(tmp_path):
    local = tmp_path / "local"
    local.mkdir()
    cloud = tmp_path / "cloud"
    cloud_logo = _write_logo(cloud, "devices", "Pi400.webp", b"webp")

    catalog = logos.load_logos(local, cloud)

    assert catalog.lookup("device", "pi 400").path == cloud_logo
    assert catalog.lookup("platform", "Amiga") is None


def test_logo_route_serves_images_with_safety_headers(
    tmp_path, sample_archive, clean_env, fake_aria2
):
    svg = _write_logo(sample_archive, "platforms", "Amiga.svg", b"<svg/>")
    _write_logo(sample_archive, "devices", "mister.png", b"\x89PNG\r\n\x1a\n")
    cfg = Settings(archive_root=sample_archive, config_dir=tmp_path / "logo-config")
    app = create_app(cfg, start_background=False, aria2=fake_aria2.client())

    with TestClient(app) as client:
        response = client.get("/logos/platform/Amiga")
        assert response.status_code == 200
        assert response.content == svg.read_bytes()
        assert response.headers["content-type"].startswith("image/svg+xml")
        assert response.headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in response.headers["content-security-policy"]
        assert response.headers["cache-control"] == "no-cache"

        png = client.get("/logos/device/MiSTer")
        assert png.status_code == 200
        assert png.headers["content-type"].startswith("image/png")
        assert png.content.startswith(b"\x89PNG")

        assert client.get("/logos/other/Amiga").status_code == 404
        assert client.get("/logos/platform/Unknown").status_code == 404
        assert client.get("/logos/platform/..%2F..%2Fetc%2Fpasswd").status_code == 404


def test_logo_route_serves_cloud_logos_with_local_fallback(
    tmp_path, sample_archive, clean_env, fake_aria2
):
    cloud = tmp_path / "cloud-archive"
    cloud_logo = _write_logo(cloud, "platforms", "Amiga.svg", b"<svg>cloud</svg>")
    _write_logo(sample_archive, "devices", "mister.png", b"\x89PNG\r\n\x1a\n")
    cfg = Settings(
        archive_root=sample_archive,
        cloud_root=cloud,
        config_dir=tmp_path / "cloud-logo-config",
    )
    app = create_app(cfg, start_background=False, aria2=fake_aria2.client())

    with TestClient(app) as client:
        platform = client.get("/logos/platform/Amiga")
        device = client.get("/logos/device/MiSTer")

        assert platform.status_code == 200
        assert platform.content == cloud_logo.read_bytes()
        assert device.status_code == 200
        assert device.headers["content-type"].startswith("image/png")


def test_pages_show_platform_and_device_logos(
    tmp_path, sample_archive, clean_env, fake_aria2
):
    _write_logo(sample_archive, "platforms", "Amiga.svg", b"<svg/>")
    _write_logo(sample_archive, "devices", "mister.svg", b"<svg/>")
    cfg = Settings(archive_root=sample_archive, config_dir=tmp_path / "logo-ui-config")
    app = create_app(cfg, start_background=False, aria2=fake_aria2.client())

    with TestClient(app) as client:
        with db.session_scope() as conn:
            conn.execute(
                "UPDATE entries SET target_device = 'MiSTer' "
                "WHERE path = '11_Device_Images/MiSTer/ImagePack'"
            )
            conn.execute(
                "UPDATE entries_fts SET target_device = 'MiSTer' "
                "WHERE rowid = (SELECT id FROM entries "
                "WHERE path = '11_Device_Images/MiSTer/ImagePack')"
            )

        archive = client.get("/archive")
        assert archive.status_code == 200
        assert 'src="/logos/platform/amiga"' in archive.text
        assert 'src="/logos/device/mister"' in archive.text
        assert "/logos/platform/doswin" not in archive.text
        assert 'class="group-icon group-icon-collection"' in archive.text
        assert 'class="platform-link"' in archive.text
        assert archive.text.count(
            '<img class="entity-logo entry-platform-logo" '
            'src="/logos/platform/amiga" alt="" aria-hidden="true">'
        ) == 1
        assert archive.text.count("entry-platform-logo") == 1

        archive_partial = client.get("/partials/archive")
        assert 'src="/logos/platform/amiga"' in archive_partial.text
        assert 'src="/logos/device/mister"' in archive_partial.text
        assert 'class="group-icon group-icon-collection"' in archive_partial.text
        assert 'class="platform-link"' in archive_partial.text
        assert 'class="entity-logo entry-platform-logo"' in archive_partial.text
        assert archive_partial.text.count("entry-platform-logo") == 1

        search = client.get("/search")
        assert search.status_code == 200
        assert 'src="/logos/platform/amiga"' in search.text
        assert 'src="/logos/device/mister"' in search.text
        assert "/logos/platform/dreamcast" not in search.text

        search_partial = client.get("/partials/search")
        assert 'src="/logos/platform/amiga"' in search_partial.text
        assert 'src="/logos/device/mister"' in search_partial.text
