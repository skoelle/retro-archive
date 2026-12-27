# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""Fetches, extracts and stores getting started guides next to archive entries."""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import re
import socket
import stat
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from .db import utc_iso
from .sidecar import SidecarError, read_meta, update_meta

log = logging.getLogger(__name__)

MAX_GUIDE_URL_LENGTH = 2048
MAX_GUIDE_TEXT_LENGTH = 200_000
MAX_GUIDE_FILE_BYTES = 1_000_000
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_REDIRECTS = 5
FETCH_TIMEOUT = 15.0
ALLOWED_CONTENT_TYPES = frozenset({"text/html", "application/xhtml+xml", "text/plain"})
GUIDE_FILE_STEM = "GETTING_STARTED"
GUIDE_FILE_SUFFIX = ".txt"
_GUIDE_FILE_RE = re.compile(r"^GETTING_STARTED(?:-\d+)?\.txt$")
FETCH_HEADERS = {
    "User-Agent": "retro-archive/1.0 (self-hosted guide fetcher)",
    "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.1",
}


class GuideError(RuntimeError):
    """Base error for getting started guide operations."""


class GuideValidationError(GuideError):
    """The entry path, URL or guide text is invalid."""


class GuideNotFound(GuideError):
    """The entry or its meta.yaml does not exist."""


class GuideFetchError(GuideError):
    """The guide URL could not be fetched or contained no readable text."""


def normalize_optional_guide_url(value: str | None) -> str:
    """Return a trimmed guide URL, or an empty string when none was provided."""
    cleaned = (value or "").strip()
    if not cleaned:
        return ""
    return normalize_guide_url(cleaned)


def normalize_guide_url(value: str | None) -> str:
    """Validate the syntax of an HTTP(S) guide URL without resolving it."""
    raw = (value or "").strip()
    if not raw:
        raise GuideValidationError("guide URL must not be empty")
    if len(raw) > MAX_GUIDE_URL_LENGTH:
        raise GuideValidationError(
            f"guide URL must be at most {MAX_GUIDE_URL_LENGTH} characters"
        )
    if any(ord(char) < 32 or ord(char) == 127 for char in raw):
        raise GuideValidationError("guide URL must not contain control characters")
    if any(char.isspace() for char in raw):
        raise GuideValidationError("guide URL must not contain whitespace")
    try:
        parts = urlsplit(raw)
    except ValueError as exc:
        raise GuideValidationError("guide URL is invalid") from exc
    if parts.scheme.lower() not in ("http", "https"):
        raise GuideValidationError("guide URL scheme must be http or https")
    host = parts.hostname
    if not host:
        raise GuideValidationError("guide URL must include a host")
    if parts.username is not None or parts.password is not None:
        raise GuideValidationError("guide URL must not contain credentials")
    try:
        port = parts.port
    except ValueError as exc:
        raise GuideValidationError("guide URL port is invalid") from exc
    if port is not None and not 1 <= port <= 65535:
        raise GuideValidationError("guide URL port is invalid")
    lowered = host.rstrip(".").lower()
    if lowered == "localhost" or lowered.endswith(".localhost"):
        raise GuideValidationError("guide URL must not target localhost")
    try:
        address = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        address = None
    if address is not None and not _is_public_ip(address):
        raise GuideValidationError("guide URL must target a public address")
    return raw


def _is_public_ip(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return bool(address.is_global and not address.is_multicast)


def validate_guide_text(value: str | None) -> str:
    """Normalize and validate guide text submitted or extracted by the app."""
    text = (value or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise GuideValidationError("guide text must not be empty")
    if len(text) > MAX_GUIDE_TEXT_LENGTH:
        raise GuideValidationError(
            f"guide text must be at most {MAX_GUIDE_TEXT_LENGTH} characters"
        )
    for char in text:
        code = ord(char)
        if code == 0 or (code < 32 and char not in "\n\t"):
            raise GuideValidationError("guide text must not contain control characters")
    return text


def _truncate_text(text: str) -> str:
    if len(text) <= MAX_GUIDE_TEXT_LENGTH:
        return text
    marker = "\n\n[Text truncated]"
    return text[: MAX_GUIDE_TEXT_LENGTH - len(marker)].rstrip() + marker


def _guide_data(meta: dict[str, Any]) -> dict[str, str]:
    raw = meta.get("getting_started")
    if not isinstance(raw, dict):
        return {"url": "", "file": "", "added": ""}
    return {
        "url": raw.get("url") if isinstance(raw.get("url"), str) else "",
        "file": raw.get("file") if isinstance(raw.get("file"), str) else "",
        "added": raw.get("added") if isinstance(raw.get("added"), str) else "",
    }


def _valid_guide_filename(name: str) -> bool:
    return (
        bool(name)
        and len(name) <= 255
        and name == Path(name).name
        and "/" not in name
        and "\\" not in name
        and not name.startswith(".")
        and name.endswith(GUIDE_FILE_SUFFIX)
    )


def _guide_file(folder: Path, meta: dict[str, Any]) -> Path | None:
    name = _guide_data(meta)["file"]
    if not _valid_guide_filename(name):
        return None
    path = folder / name
    try:
        if path.is_symlink() or not path.is_file():
            return None
    except OSError:
        return None
    return path


def has_guide(folder: Path, meta: dict[str, Any] | None = None) -> bool:
    """Return whether the entry references a readable regular guide text file."""
    if meta is None:
        try:
            meta = read_meta(folder)
        except SidecarError as exc:
            log.warning("could not read meta for guide check in %s: %s", folder, exc)
            return False
    if not isinstance(meta, dict):
        return False
    path = _guide_file(folder, meta)
    if path is None:
        return False
    try:
        return path.stat().st_size > 0
    except OSError:
        return False


def initial_guide_meta(url: str) -> dict[str, Any]:
    """Build metadata for a guide URL whose text has not been fetched yet."""
    return {"url": normalize_guide_url(url), "file": None, "added": utc_iso()}


def _guide_folder(archive_root: Path, relative_path: str) -> Path:
    from .entries import EntryNotFound, EntryValidationError, _entry_folder

    try:
        return _entry_folder(archive_root, relative_path)
    except EntryNotFound as exc:
        raise GuideNotFound(str(exc)) from exc
    except EntryValidationError as exc:
        raise GuideValidationError(str(exc)) from exc


def _guide_version_files(folder: Path) -> list[Path]:
    files: list[Path] = []
    try:
        candidates = list(folder.iterdir())
    except OSError:
        return files
    for candidate in candidates:
        if not _GUIDE_FILE_RE.fullmatch(candidate.name):
            continue
        try:
            info = candidate.lstat()
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode):
            files.append(candidate)
    return sorted(files)


def load_guide(archive_root: Path, relative_path: str) -> dict[str, Any]:
    """Load the stored guide metadata and text for one entry."""
    folder = _guide_folder(archive_root, relative_path)
    try:
        meta = read_meta(folder)
    except SidecarError as exc:
        raise GuideValidationError(str(exc)) from exc
    if meta is None:
        raise GuideNotFound("entry has no meta.yaml")
    data = _guide_data(meta)
    path = _guide_file(folder, meta)
    result: dict[str, Any] = {
        "url": data["url"],
        "file": data["file"],
        "added": data["added"],
        "text": "",
        "available": False,
        "error": "",
        "versions": len(_guide_version_files(folder)),
    }
    if path is None:
        return result
    try:
        size = path.stat().st_size
        if size > MAX_GUIDE_FILE_BYTES:
            result["error"] = "Guide text file is too large."
            return result
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        log.warning("could not read guide text %s: %s", path, exc)
        result["error"] = "Guide text file could not be read."
        return result
    result["text"] = text
    result["available"] = bool(text.strip())
    return result


def _write_new_guide_file(folder: Path, text: str) -> str:
    data = text.encode("utf-8")
    for index in range(1, 10000):
        name = (
            f"{GUIDE_FILE_STEM}{GUIDE_FILE_SUFFIX}"
            if index == 1
            else f"{GUIDE_FILE_STEM}-{index}{GUIDE_FILE_SUFFIX}"
        )
        target = folder / name
        try:
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            continue
        except OSError as exc:
            raise GuideError(f"could not write guide text: {exc}") from exc
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            try:
                target.unlink()
            except OSError:
                pass
            raise GuideError(f"could not write guide text: {exc}") from exc
        return name
    raise GuideError("could not find a free guide filename")


def save_guide(
    archive_root: Path,
    relative_path: str,
    url: str,
    text: str,
    location: str = "local",
) -> dict[str, Any]:
    """Store guide text in a new file, point meta.yaml at it and refresh the index."""
    from . import scanner
    from .entries import ENTRY_LOCK

    clean_url = normalize_guide_url(url)
    clean_text = validate_guide_text(text)
    with ENTRY_LOCK:
        folder = _guide_folder(archive_root, relative_path)
        try:
            meta = read_meta(folder)
        except SidecarError as exc:
            raise GuideValidationError(str(exc)) from exc
        if meta is None:
            raise GuideNotFound("entry has no meta.yaml")
        filename = _write_new_guide_file(folder, clean_text)
        fields = {
            "getting_started": {
                "url": clean_url,
                "file": filename,
                "added": utc_iso(),
            }
        }
        try:
            update_meta(folder, fields)
        except SidecarError as exc:
            try:
                (folder / filename).unlink()
            except OSError:
                log.warning("could not remove orphan guide file %s", folder / filename)
            raise GuideValidationError(f"could not write meta.yaml: {exc}") from exc
        if not scanner.index_entry(archive_root, folder, location):
            log.warning("saved guide for %s but index update failed", folder)
        return {
            "url": clean_url,
            "file": filename,
            "added": fields["getting_started"]["added"],
            "text": clean_text,
            "available": True,
            "error": "",
        }


async def _resolve_public_host(host: str, port: int) -> None:
    try:
        infos = await asyncio.to_thread(
            socket.getaddrinfo, host, port, 0, socket.SOCK_STREAM
        )
    except OSError as exc:
        raise GuideFetchError(f"could not resolve guide host: {exc}") from exc
    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for info in infos:
        try:
            addresses.append(ipaddress.ip_address(info[4][0].split("%", 1)[0]))
        except ValueError:
            continue
    if not addresses:
        raise GuideFetchError("guide host did not resolve to an address")
    if any(not _is_public_ip(address) for address in addresses):
        raise GuideFetchError("guide URL resolves to a non-public address")


async def _validate_fetch_target(url: str) -> str:
    clean = normalize_guide_url(url)
    parts = urlsplit(clean)
    port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    await _resolve_public_host(parts.hostname or "", port)
    return clean


class _Node:
    __slots__ = ("tag", "attrs", "children")

    def __init__(self, tag: str, attrs: dict[str, str] | None = None) -> None:
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list[_Node | str] = []


_VOID_TAGS = frozenset(
    {
        "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "param", "source", "track", "wbr",
    }
)


class _TreeParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("root")
        self.stack = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _Node(tag, {key: value or "" for key, value in attrs})
        self.stack[-1].children.append(node)
        if tag not in _VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _Node(tag, {key: value or "" for key, value in attrs})
        self.stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if data:
            self.stack[-1].children.append(data)


_IGNORED_TAGS = frozenset(
    {
        "script", "style", "noscript", "svg", "template", "nav", "header",
        "footer", "form", "button", "select", "textarea", "iframe", "canvas",
        "dialog", "img", "picture", "video", "audio", "source", "input",
    }
)
_BLOCK_CONTAINER_TAGS = frozenset(
    {
        "div", "section", "article", "main", "aside", "details", "summary",
        "figure", "figcaption", "dl", "dt", "dd", "center", "blockquote",
    }
)
_HEADING_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}


def _ignored(node: _Node) -> bool:
    if node.tag in _IGNORED_TAGS:
        return True
    if "hidden" in node.attrs or node.attrs.get("aria-hidden", "").lower() == "true":
        return True
    classes = set(node.attrs.get("class", "").split())
    if classes & {"sr-only", "visually-hidden", "screen-reader-text", "sl-skip-link"}:
        return True
    role = node.attrs.get("role", "").lower()
    return role in ("navigation", "banner", "contentinfo")


def _find_first(node: _Node, tags: tuple[str, ...]) -> _Node | None:
    for child in node.children:
        if isinstance(child, _Node):
            if child.tag in tags and not _ignored(child):
                return child
            found = _find_first(child, tags)
            if found is not None:
                return found
    return None


def _collapse(value: str) -> str:
    return " ".join(value.split())


def _inline_text(node: _Node) -> str:
    parts: list[str] = []
    for child in node.children:
        if isinstance(child, str):
            parts.append(child)
        elif not _ignored(child):
            if child.tag == "br":
                parts.append(" ")
            else:
                parts.append(_inline_text(child))
    return "".join(parts)


def _raw_text(node: _Node) -> str:
    parts: list[str] = []
    for child in node.children:
        if isinstance(child, str):
            parts.append(child)
        elif not _ignored(child):
            parts.append(_raw_text(child))
    return "".join(parts)


def _list_lines(node: _Node, *, ordered: bool, depth: int = 0) -> list[str]:
    lines: list[str] = []
    index = 1
    for child in node.children:
        if not isinstance(child, _Node) or child.tag != "li" or _ignored(child):
            continue
        direct: list[str] = []
        nested: list[_Node] = []
        for grandchild in child.children:
            if isinstance(grandchild, str):
                direct.append(grandchild)
            elif grandchild.tag in ("ul", "ol"):
                nested.append(grandchild)
            elif not _ignored(grandchild):
                direct.append(_inline_text(grandchild))
        text = _collapse("".join(direct))
        marker = f"{index}." if ordered else "-"
        if text:
            lines.append(f"{'  ' * depth}{marker} {text}")
        index += 1
        for list_node in nested:
            lines.extend(
                _list_lines(
                    list_node,
                    ordered=list_node.tag == "ol",
                    depth=depth + 1,
                )
            )
    return lines


def _table_rows(node: _Node, rows: list[_Node]) -> None:
    for child in node.children:
        if not isinstance(child, _Node) or _ignored(child):
            continue
        if child.tag == "tr":
            rows.append(child)
        elif child.tag in ("thead", "tbody", "tfoot"):
            _table_rows(child, rows)


def _render_table(node: _Node, blocks: list[str]) -> None:
    rows: list[_Node] = []
    _table_rows(node, rows)
    rendered: list[tuple[bool, list[str]]] = []
    for row in rows:
        cells: list[str] = []
        header = False
        for child in row.children:
            if isinstance(child, _Node) and child.tag in ("th", "td") and not _ignored(child):
                cells.append(_collapse(_inline_text(child)))
                header = header or child.tag == "th"
        if any(cells):
            rendered.append((header, cells))
    lines: list[str] = []
    for index, (header, cells) in enumerate(rendered):
        lines.append(" | ".join(cells))
        if index == 0 and header and len(rendered) > 1:
            lines.append(" | ".join("---" for _ in cells))
    if lines:
        blocks.append("\n".join(lines))


def _render_children(node: _Node, blocks: list[str]) -> None:
    buffer: list[str] = []

    def flush() -> None:
        text = _collapse("".join(buffer))
        buffer.clear()
        if text:
            blocks.append(text)

    for child in node.children:
        if isinstance(child, str):
            buffer.append(child)
            continue
        if _ignored(child):
            continue
        tag = child.tag
        if tag in _HEADING_TAGS:
            flush()
            text = _collapse(_inline_text(child))
            if text:
                blocks.append(f"{'#' * _HEADING_TAGS[tag]} {text}")
        elif tag == "p":
            flush()
            text = _collapse(_inline_text(child))
            if text:
                blocks.append(text)
        elif tag == "pre":
            flush()
            text = _raw_text(child).strip("\n")
            if text.strip():
                blocks.append(text)
        elif tag in ("ul", "ol"):
            flush()
            lines = _list_lines(child, ordered=tag == "ol")
            if lines:
                blocks.append("\n".join(lines))
        elif tag == "table":
            flush()
            _render_table(child, blocks)
        elif tag == "hr":
            flush()
            blocks.append("---")
        elif tag == "br":
            buffer.append(" ")
        elif tag in _BLOCK_CONTAINER_TAGS:
            flush()
            _render_children(child, blocks)
            flush()
        else:
            buffer.append(_inline_text(child))
    flush()


def extract_text_from_html(html: str) -> str:
    """Extract readable plain text from an HTML page."""
    parser = _TreeParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception as exc:  # noqa: BLE001
        raise GuideFetchError(f"could not parse guide page: {exc}") from exc
    content = (
        _find_first(parser.root, ("article",))
        or _find_first(parser.root, ("main",))
        or _find_first(parser.root, ("body",))
        or parser.root
    )
    blocks: list[str] = []
    _render_children(content, blocks)
    text = "\n\n".join(block.strip() for block in blocks if block.strip())
    return _truncate_text(text.strip())


def _normalize_plain_text(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    output: list[str] = []
    blank = 0
    for raw_line in normalized.split("\n"):
        line = raw_line.rstrip()
        if not line:
            blank += 1
            if blank <= 1:
                output.append("")
            continue
        blank = 0
        output.append(line)
    return _truncate_text("\n".join(output).strip())


async def fetch_guide_text(
    url: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> str:
    """Fetch an HTTP(S) page and return its main content as readable plain text."""
    current = await _validate_fetch_target(url)
    timeout = httpx.Timeout(FETCH_TIMEOUT)
    redirects = 0
    try:
        async with httpx.AsyncClient(
            transport=transport,
            timeout=timeout,
            follow_redirects=False,
            headers=FETCH_HEADERS,
        ) as client:
            while True:
                async with client.stream("GET", current) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location")
                        if not location:
                            raise GuideFetchError("guide redirect has no location")
                        redirects += 1
                        if redirects > MAX_REDIRECTS:
                            raise GuideFetchError("too many guide redirects")
                        next_url = urljoin(current, location)
                        current = await _validate_fetch_target(next_url)
                        continue
                    if response.status_code != 200:
                        raise GuideFetchError(
                            f"guide URL returned HTTP {response.status_code}"
                        )
                    content_type = response.headers.get("content-type", "")
                    media_type = content_type.split(";", 1)[0].strip().lower()
                    if media_type not in ALLOWED_CONTENT_TYPES:
                        raise GuideFetchError(
                            f"unsupported guide content type: {media_type or 'unknown'}"
                        )
                    length_header = response.headers.get("content-length", "")
                    if length_header.isdigit() and int(length_header) > MAX_RESPONSE_BYTES:
                        raise GuideFetchError("guide response is too large")
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        data.extend(chunk)
                        if len(data) > MAX_RESPONSE_BYTES:
                            raise GuideFetchError("guide response is too large")
                    encoding = response.charset_encoding or "utf-8"
                    try:
                        text = bytes(data).decode(encoding, errors="replace")
                    except LookupError:
                        text = bytes(data).decode("utf-8", errors="replace")
                    break
    except httpx.HTTPError as exc:
        raise GuideFetchError(f"could not fetch guide URL: {exc}") from exc
    extracted = (
        _normalize_plain_text(text)
        if media_type == "text/plain"
        else extract_text_from_html(text)
    )
    if not extracted.strip():
        raise GuideFetchError("guide page did not contain readable text")
    return extracted


async def fetch_and_store(
    archive_root: Path,
    relative_path: str,
    url: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    location: str = "local",
) -> dict[str, Any]:
    """Fetch guide text and store it for an entry."""
    clean_url = normalize_guide_url(url)
    text = await fetch_guide_text(clean_url, transport=transport)
    return save_guide(archive_root, relative_path, clean_url, text, location)


async def fetch_and_store_quiet(
    archive_root: Path,
    relative_path: str,
    url: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    location: str = "local",
) -> bool:
    """Best-effort guide fetch for background categorization; never raises."""
    try:
        await fetch_and_store(
            archive_root,
            relative_path,
            url,
            transport=transport,
            location=location,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("could not fetch guide for %s from %s: %s", relative_path, url, exc)
        return False
    log.info("stored getting started guide for %s", relative_path)
    return True
