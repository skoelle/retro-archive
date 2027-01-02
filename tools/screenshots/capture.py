# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Captures documentation screenshots from the deterministic demo archive."""
from __future__ import annotations

import argparse
import shutil
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import uvicorn

from app.config import Settings
from app.main import create_app
from tools.screenshots.demo_data import build_demo_environment

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = ROOT / "docs" / "screenshots" / "ui"
DEFAULT_WORK_DIR = (
    Path("/tmp/retro-archive-screenshots")
    if Path("/tmp").is_dir()
    else Path(tempfile.gettempdir()) / "retro-archive-screenshots"
)
VIEWPORT = {"width": 1440, "height": 900}

SHOTS: tuple[dict[str, Any], ...] = (
    {
        "name": "01-archive.png",
        "url": "/archive",
        "selector": None,
    },
    {
        "name": "02-entry.png",
        "url": "/archive/entry?" + urlencode(
            {"path": "01_Collections/Amiga/Amiga Demo Collection"}
        ),
        "selector": None,
    },
    {
        "name": "03-search.png",
        "url": "/search?" + urlencode({"q": "amiga"}),
        "selector": None,
    },
    {
        "name": "04-inbound.png",
        "url": "/inbound",
        "selector": None,
    },
    {
        "name": "05-downloads.png",
        "url": "/",
        "selector": "#downloads",
    },
    {
        "name": "06-admin.png",
        "url": "/admin",
        "selector": None,
    },
)


class _MissingPlaywright(RuntimeError):
    """Optional screenshot dependency is not installed."""


class _DemoAria2Status:
    files: list[str] = []
    directory = ""
    followed_by: list[str] = []


class _DemoAria2:
    """Static aria2 stub so the Admin page shows a reachable sidecar."""

    async def active_gids(self, timeout: float = 2.0) -> list[str]:
        return ["demo-active"]

    async def waiting_gids(self, timeout: float = 2.0) -> list[str]:
        return ["demo-waiting-1", "demo-waiting-2"]

    async def tell_status(
        self, gid: str, keys: list[str] | None = None, timeout: float = 2.0
    ) -> _DemoAria2Status:
        return _DemoAria2Status()

    async def aclose(self) -> None:
        return None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_server(port: int, thread: threading.Thread) -> None:
    deadline = time.monotonic() + 20
    url = f"http://127.0.0.1:{port}/healthz"
    while time.monotonic() < deadline:
        if not thread.is_alive():
            raise RuntimeError("screenshot server stopped before becoming ready")
        try:
            with urllib.request.urlopen(url, timeout=1):
                return
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.1)
    raise RuntimeError("screenshot server did not become ready")


def _cleanup_work_dir(work_dir: Path) -> None:
    for name in ("archive", "cloud", "config", "backup"):
        target = work_dir / name
        if target.exists() and not target.is_symlink() and target.is_dir():
            shutil.rmtree(target)
    try:
        work_dir.rmdir()
    except OSError:
        pass


def _start_server(settings: Settings) -> tuple[uvicorn.Server, threading.Thread, int]:
    port = _free_port()
    app = create_app(settings, start_background=False, aria2=_DemoAria2())
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="screenshot-server", daemon=True)
    thread.start()
    _wait_for_server(port, thread)
    return server, thread, port


def _capture(output: Path, work_dir: Path, keep: bool) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise _MissingPlaywright from exc

    output.mkdir(parents=True, exist_ok=True)
    settings = build_demo_environment(work_dir)
    server: uvicorn.Server | None = None
    thread: threading.Thread | None = None
    try:
        server, thread, port = _start_server(settings)
        base_url = f"http://127.0.0.1:{port}"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                args=["--hide-scrollbars", "--force-color-profile=srgb"]
            )
            try:
                context = browser.new_context(
                    viewport=VIEWPORT,
                    device_scale_factor=1,
                    color_scheme="light",
                    locale="en-US",
                    timezone_id="UTC",
                    reduced_motion="reduce",
                )
                page = context.new_page()
                for shot in SHOTS:
                    page.goto(base_url + shot["url"], wait_until="networkidle")
                    page.wait_for_function("document.fonts.status === 'loaded'")
                    if shot["selector"]:
                        page.locator(shot["selector"]).scroll_into_view_if_needed()
                    page.wait_for_timeout(200)
                    target = output / shot["name"]
                    page.screenshot(path=str(target), full_page=False)
                    print(f"wrote {target.relative_to(ROOT)}")
            finally:
                browser.close()
    finally:
        if server is not None:
            server.should_exit = True
        if thread is not None:
            thread.join(timeout=10)
        if not keep:
            _cleanup_work_dir(work_dir)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate fictional demo data and capture UI screenshots."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"screenshot output directory (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=DEFAULT_WORK_DIR,
        help=f"temporary demo data directory (default: {DEFAULT_WORK_DIR})",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="keep the generated demo data directory for inspection",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        _capture(args.output.resolve(), args.work_dir.resolve(), args.keep)
    except _MissingPlaywright:
        print(
            "Playwright is required: .venv/bin/pip install -r requirements-screenshots.txt "
            "&& .venv/bin/python -m playwright install chromium"
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
