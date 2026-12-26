# SPEC: retro-archive

Normative source of truth for behavior. Status and decisions live in `PLAN.md`, rules for agents in `AGENTS.md`.

## 1. Purpose

Self-hosted service (one container, one Python process) that:

- accepts download links (iPhone share sheet, optional mail) and downloads them via aria2 into `_inbound/`,
- lets the user categorize inbound items into a fixed folder taxonomy,
- keeps a searchable catalog of the retro archive (collections, games, ROM directories, device images, emulators),
- mirrors the archive on demand to an exFAT USB disk.

Retro content, retro books and documentation in `54_Documentation`, retro-community event photos in `92_Event_Photos`, retro-game videos (for example intros and trailers) and retro-game music (soundtracks) in `91_media`, and personal PC savegames in `84_PC_Savegames` are in scope. Films, series, concerts, general non-retro books and other non-retro media remain out of scope.

## 2. Principles

1. **The filesystem is the single source of truth.** SQLite is a disposable index, rebuildable at any time by scanning for `meta.yaml`.
2. **Never extract archives.** zip, 7z, rar, iso and img stay as they are.
3. **Never delete user data.** Duplicates are flagged, not removed.
4. **Folder level first.** Metadata is per entry folder, not per file.
5. **No login in the app.** Access is controlled outside the app (reverse proxy such as nginx/Authelia, or LAN/VPN); `POST /api/inbox` is open inside that boundary and uses no token.

## 3. Non-goals (phase 1)

- ROM-level scanning, dedup, No-Intro/Redump matching.
- Per-file metadata.
- Launching emulators.
- Films, series, concerts and other non-retro media, even inside `91_media`.
- Private retro photo collections, museum photos and general non-event photos outside `92_Event_Photos`.
- Non-PC savegames outside the dedicated `84_PC_Savegames` group.

## 4. Directory taxonomy

The numeric prefixes are real folder names (on the NAS and on the USB disk). Gaps are intentional, so new top-level groups can be inserted later.

```
<ARCHIVE_ROOT>/
  _inbound/            new, uncategorized items (downloads, imports)
  01_Collections/      large curated packs, grouped by computer/system
  02_Games/            games, grouped by console
  04_RomsDirs/         raw ROM directories
  07_Metadata/         databases, dumps and metadata about games
  11_Device_Images/    images and packs per target device
  51_BBS/              BBS software and terminal tools
  52_Sound/            audio and music software
  53_Graphics/         graphics and pixel-art software
  54_Documentation/    retro books, manuals and documentation about computers and games
  81_Misc_Emulators/   emulators and emulator-related tools
  82_System_Software/  OS, firmware, AI and general utility software (never games)
  83_Tools_PC_Games/   tools and utilities for modern Windows 10+ PC games
  84_PC_Savegames/     personal savegames for PC games, separate entries per game
  85_PC_Mods/          PC game mods and mod collections for modern Windows games
  91_media/            retro-game videos (intros, trailers) and game music (`Music` / `Video`)
  92_Event_Photos/     photos of retro fairs and community meetups (`Fairs` / `Meetups`)
```

Rules:

- Level 2 is the platform or device (e.g. `Atari ST`, `Amiga`, `DOS_WIN`, `Dreamcast`, `MiSTer`); for `54_Documentation` it is the subject platform the work is about (or `General`), for `84_PC_Savegames` it is `Windows`, for `91_media` the media type (`Music` or `Video`) and for `92_Event_Photos` the event type (`Fairs` or `Meetups`).
- Canonical platform names:
  - `DOS_WIN` covers retro DOS and Windows through Windows 98 (including Windows 95/98 and DOS-era PC content); it is never used for modern Windows content.
  - `Windows` is the platform for modern Windows (Windows 10/11-era) games, mods, tools, software and savegames; it is used for all modern Windows content (not `Windows 11`). No platform-folder rename is planned.
  - `Atari ST` is the canonical spelling, including the space.
  - `GameCube_Wii` is the combined platform for emulator content covering both GameCube and Wii; it avoids a separate multiplatform label. Single-console-specific entries may use `GameCube` or `Wii` when appropriate.
- The `5x` groups hold non-emulator software and documentation by topic: `51_BBS` (BBS software and terminal tools), `52_Sound` (audio/music software), `53_Graphics` (graphics/pixel-art software) and `54_Documentation` (retro books, manuals and documentation about computers and games). Entries use `<group>/<platform>/<entry>`; for the software groups `platform` is the actual target platform (for example `Windows`) and `kind` is `tool` unless a more specific non-game kind applies.
- `54_Documentation` holds retro books (`kind: book`), manuals and hardware/software documentation (`kind: documentation`), and retro magazines (existing `kind: magazine`); the level-2 folder is the platform the work is about (for example `Amiga` or `DOS_WIN`), or `General` for cross-platform works. General non-retro books and documentation do not belong in the archive.
- The `8x` groups hold software and never games; tools and miscellaneous software belong there.
- `83_Tools_PC_Games` is for tools and utilities for modern Windows 10+ PC games (trainers, mod managers, cheat tables). It does not mean retro `DOS_WIN`, Windows 95/98 or DOS content; those stay under `02_Games/DOS_WIN` or `01_Collections`.
- `83_Tools_PC_Games` places entries directly under the group (`<group>/<entry>`, similar to `04_RomsDirs` entries without a platform level); platform metadata edits do not move entries lacking the `<group>/<platform>/<entry>` layout.
- `84_PC_Savegames` holds personal save data for PC games as separate entries under `<group>/Windows/<entry>` with `kind: savegame`; keep one representation per save entry (extracted folder or archive) and never mix savegames with games, tools, software or media.
- `85_PC_Mods` holds PC game mods and mod collections as entries directly under the group (`<group>/<entry>`) with `platform: Windows`; keep mods separate from tools, savegames, games and software.
- `91_media` holds only retro-game videos (for example intros and trailers) and retro-game music (soundtracks); films, series, concerts and other non-retro media do not belong in the archive.
- `92_Event_Photos` holds photos of retro fairs and community meetups as entries under `<group>/Fairs/<entry>` or `<group>/Meetups/<entry>` with `kind: photos`; entry names typically combine event and year (for example `Revision 2025`), and private retro photo collections or general non-event photos do not belong in the archive.
- An **entry** is a folder that contains `meta.yaml`. Everything below it is opaque: a folder with thousands of files is one index row.
- Folders starting with `_` (for example `_inbound`, `_workbench`) and metadata folders such as `@eaDir` are not entries and are skipped by the scanner.
- A lone archive or image is wrapped into a folder of the same base name when it is categorized.
- Original names are kept. The app never renames user files.

## 5. meta.yaml (per entry folder)

```yaml
schema: 1
title: "Example Collection 2024.10"
kind: collection        # collection | game | roms | device_image | emulator | magazine | metadata | book | documentation | tool | music | video | photos | savegame | other
platform: Amiga         # computer or console
target_device: null     # e.g. MiSTer, Batocera
packaging: archive      # folder | archive | image | file
needs_extract: false
size_bytes: 4294967296
source:
  url: https://example.org/file.7z
  added: 2026-12-24
tags: [amiga, mister]
usb: false              # include in USB mirror
getting_started:
  url: https://example.org/getting-started/
  file: GETTING_STARTED.txt   # null while only the source URL is stored
  added: 2026-12-25T12:00:00Z
duplicate_of: null      # relative path, informational only
notes: ""
```

- Unknown keys are preserved on write.
- Optional keys may be missing.
- The app only writes `meta.yaml` on explicit user action (categorize, edit, device backfill apply, saving a getting started guide, or submitting a download with a getting started URL).
- For `kind: device_image`, a missing `target_device` is derived from `<CONFIG_DIR>/devices.yaml` (canonical device names plus aliases) with priority: level-2 path folder exact normalized name/alias, entry folder name, title, source URL. The longest normalized name/alias contained in the checked text wins; no match leaves `target_device` null. An existing non-empty `target_device` always wins and is never overwritten. Inbound categorization and automatic categorization from a download job apply the derivation automatically and accept an optional explicit `target_device` override (configured aliases are canonicalized to the configured spelling); an explicit override always wins over the derived value and is written with the explicit categorization action.
- Editing (`/archive/edit`) updates `title`, `kind`, `platform`, `packaging`, `target_device`, `needs_extract`, `tags`, `usb`, `duplicate_of` and `notes`. `schema`, `size_bytes`, `source` and unknown keys are preserved/read-only. Changing `platform` reuses an existing platform spelling case-insensitively, moves the entry folder to `<group>/<platform>/<entry>`, updates `meta.yaml` and the index, and fails without changes when the target already exists; entries outside the `<group>/<platform>/<entry>` layout and case-only folder differences do not move. Invalid paths, invalid values, conflicts or invalid YAML leave the file untouched; successful writes are atomic and refresh the index immediately.

## 5.1 Getting started guides

- An entry can carry an installation or getting started guide as UTF-8 plain text in a file inside the entry folder. `meta.yaml` records `getting_started.url`, `getting_started.file` and `getting_started.added` (UTC ISO timestamp). `file` is `null` when only the source URL is stored and no text has been loaded yet.
- Guide text files are app-managed and never overwritten. The first save creates `GETTING_STARTED.txt`; every later save (replacement, manual update or fetched update) creates the next free `GETTING_STARTED-N.txt` and updates the pointer in `meta.yaml`, leaving old guide files untouched. Writes use exclusive file creation; `meta.yaml` is updated atomically under the entry lock and the index row is refreshed immediately.
- `GET /archive/entry?path=...` shows entry details and the guide (source URL, saved timestamp, plain text). Archive and search entry cards link to this page and show a `Guide` or `No guide` badge derived from `has_guide`. `/archive/edit` remains reachable separately.
- `POST /archive/guide/fetch` validates and fetches a guide URL and returns an editable preview without writing anything. `POST /archive/guide` saves reviewed or manually pasted text with a required HTTP(S) source URL. Fetch failures still show the form and an open manual-paste fallback.
- Fetching accepts only `http` and `https` URLs without credentials, resolves the host and rejects non-public addresses (including localhost, loopback, private, link-local, reserved and multicast ranges) for the initial URL and every redirect. Redirects are limited, responses are capped by size and time, and only HTML, XHTML or plain text content is accepted. HTML extraction prefers `<article>`, then `<main>`, then `<body>`, keeps headings, paragraphs, lists, tables, code blocks and aside notes, and drops navigation, scripts, styles, forms and hidden/screen-reader-only labels. Pages requiring JavaScript are not rendered; extraction errors or poor results use the editable preview or manual paste. Stored text is limited to 200,000 characters and 1,000,000 bytes on disk.
- Saving is an explicit user action and supports adding a guide later or replacing an existing one. `has_guide` in the index is true only when `meta.yaml` points to a non-symlink regular non-empty file; guide content is not stored in SQLite and is not part of FTS5 search.
- The guide file lives inside the entry folder, so USB mirrors copy it with the entry automatically.

## 5.2 Entry contents and media

- `GET /archive/entry?path=...` includes a read-only **Contents** section. It lists direct children of the entry folder, or of an optional `subdir` below it, with folder breadcrumbs, names, folder/file type and file sizes. Folders sort before files, then by case-insensitive name; only `.DS_Store`, `@eaDir`, `#recycle`, `meta.yaml`, symlinks and special files are not listed. Other names starting with `_` or `.` are listed and navigable at every level (for example `_Soundtrack/_bonus.mp3`); entry paths themselves keep the existing scanner-visible validation. Listing failures render an error in the section without failing the entry page.
- Contents are read from the filesystem on demand and are not indexed: no per-file rows, FTS entries or schema changes are added. The listing uses `contents_offset` pagination (100 items per page, maximum 200) and folder navigation links preserve the entry path. Unsafe, absolute or traversal-like `subdir`/`file` paths are rejected without leaving the entry folder.
- Listings scan direct children for names and folder/file type without stat-ing file sizes, filter hidden/symlink/special names, sort, paginate, and only then `stat` the requested page (at most 200 entries) for file sizes. A disposable in-memory per-process cache stores the scanned name/type list keyed by directory path and directory signature (`st_ino`, `st_mtime_ns`, `st_size`), invalidating automatically when the directory changes; LRU eviction limits it to 32 folders and it adds no database or filesystem index. Large-directory scans run in a worker thread: the entry page waits up to 2 seconds, and if the scan is still running renders a pending status message (`Contents listing is being prepared for this large folder; try again shortly.`) without blocking the event loop; the background scan finishes and the next request serves the cached listing. Sync `contents.list_folder` remains for direct/small use with the same scanning/pagination rules.
- Audio and video files with an allowlisted browser media extension (for example `mp3`, `ogg`, `oga`, `opus`, `wav`, `flac`, `m4a`, `aac`, `mp4`, `m4v`, `webm`, `ogv`, `mov`, `mkv`) are marked as media. Selecting one with `file=<relative path inside entry>` shows an inline `<audio controls>` or `<video controls>` player plus **Open media** and **Download** links.
- `GET /archive/file?path=...&file=...` serves only allowlisted audio/video files that resolve to a regular non-symlink file inside a valid entry. Unsafe paths, hidden system names (`.DS_Store`, `@eaDir`, `#recycle`, `meta.yaml`) and symlinks return `400`, missing entries/folders/files return `404`, unsupported media types return `415`. Responses use the allowlisted MIME type, `Content-Disposition: inline`, `X-Content-Type-Options: nosniff`, `Cache-Control: private, max-age=3600`, and support `GET`, `HEAD` and HTTP byte ranges.
- Playback is read-only: the contents browser and media endpoint never write, upload or modify archive files, and no transcoding is performed. Browser codec support varies by format and container (notably `mkv`); the player is attempted for allowlisted video types and the Open media/Download fallback remains available.

## 6. Components

- **API/UI:** FastAPI. Jinja2 + HTMX, mobile-first, no build step. Pages: `/` (status, download form with optional guide URL, categorization and downloads), `/archive` (catalog overview, group filter, rescan and explicit device backfill preview/apply), `/archive/entry` (entry details, contents listing and getting started guide, fetch preview and save), `/archive/file` (allowlisted inline audio/video with range support), `/archive/edit` (metadata editing), `/inbound` (categorization), `/search` (catalog search with platform/kind/device filters); HTMX fragments live under `/partials/`.
- **Downloader:** aria2 via JSON-RPC (HTTP, FTP, archive.org direct links and single-URL `magnet:` or direct `.torrent` URL BitTorrent downloads). Single-URL downloads land directly in `_inbound/`; a torrent creates its own top-level folder there; multi-URL jobs download sequentially into `_inbound/<title>/` (one file at a time, at most one active GID per job). aria2 runs with `allow-overwrite=false` and `auto-file-renaming=true`, so existing files are never overwritten, and `file-allocation=none`, so share filesystems without `fallocate` support work. For magnets and `.torrent` URLs, aria2 also receives `seed-time=0` (no seeding after completion) and `bt-save-metadata=false` (no stray `.torrent` file); direct `.torrent` URLs additionally receive `follow-torrent=mem` so the fetched torrent is followed in memory and not written to disk. No BitTorrent ports are published by the sidecar, though peer piece exchange during the download is inherent to BitTorrent.
- **Queue/worker:** DB-backed `jobs` table (schema v9), statuses `queued`, `running`, `done`, `failed`, `cancelled`, exactly one worker. Each row stores URL (first URL for multi-URL jobs), title, note, optional `guide_url`, optional category intent (`category_group`, `category_platform`, `category_kind`, `category_target_device`), category outcome (`category_status`, `category_path`, `category_error`), aria2 GID, byte counters, error, timestamps, `files` (a JSON list of paths relative to `_inbound/` populated on `done`) and `items` (a JSON list of per-URL states with URL, GID, status, byte counters, error and files). Aria2-reported paths are converted to relative paths and validated under `_inbound/`; absolute paths outside or unsafe paths are discarded. On worker startup, active/waiting aria2 GIDs that do not belong to any `queued`/`running` job (including `followedBy` children of tracked GIDs) are removed with `forceRemove` before processing resumes. aria2 JSON-RPC requests use a 120-second timeout; progress polling requests only status/byte/directory/error/`followedBy` fields with `aria2.tellStatus` keys, and the full file list is fetched only on completion. When aria2 reports `followedBy` (BitTorrent magnet/`.torrent` metadata followed by the actual torrent download), only a single followed GID is supported: the job switches to that child GID, persists it in its item state, and keeps polling it instead of treating the metadata GID as complete. Transport errors (`Aria2TransportError`) during status polling or startup reattach retry `aria2.tellStatus` every 10 seconds for up to 5 minutes (configurable retry timeout and interval on the queue) before the job is marked failed; partial files and `.aria2` control files are never deleted by the app, and non-transport RPC errors fail immediately. After the retry budget is exhausted, transport/RPC errors while polling a known GID trigger `aria2.forceRemove` for that GID and stop remaining items of the job (remaining items are cancelled with a skipped error); if cleanup fails, the worker pauses before starting another job until `forceRemove` succeeds. Multi-URL jobs require a safe `title` folder name; existing staging folders are rejected without overwriting. The unique index covers only active statuses (`queued`, `running`); finished duplicates are handled by the enqueue logic, and duplicate checks consider every URL in the job. On startup, `running` jobs are requeued; stored aria2 GIDs are reattached when still known; completed items are skipped, unfinished items resume in order, and missing GIDs are queued again. Jobs with category intent start as `category_status: pending`; after a successful download the worker categorizes the single top-level result using the rules in section 8, passes the job's optional `target_device` override, and records `done` plus `category_path`, or `failed` plus `category_error` while leaving the item in `_inbound/`. For multi-URL jobs, any failed URL marks the job failed after the remaining URLs were attempted; files stay in `_inbound/<title>/`, `files` is empty and categorization does not run. Failed or cancelled downloads clear the pending category status. Pending categorizations are processed by the worker and retried after a restart. When the matched source job has a `guide_url`, categorization stores it in `getting_started.url` with `file: null`; after the move and index update, the worker makes a best-effort fetch that stores the text. Fetch failures are logged and leave the URL in place without changing the download or category status.
- **Status UI:** the landing page has the download form and lists the latest jobs with status, progress, age, error and classification target/result, polling `/partials/jobs` every 5 seconds with locally vendored HTMX (no CDN, no `location.reload`). Failed and cancelled jobs offer a `Dismiss` button (`POST /jobs/{id}/dismiss`, returning the updated jobs partial for HTMX or a `303` redirect to `/#downloads`). Dismiss deletes only that job row from SQLite; `queued`, `running`, `done` jobs and all archive/inbound files are never deleted, and other dismiss requests return `409`.
- **Inbound/metadata:** `sidecar.py` reads and writes `meta.yaml` with a safe YAML loader, preserves unknown keys and replaces the file atomically. `inbound.py` lists `_inbound/` and performs categorization moves under a process lock; `devices.py` loads `<CONFIG_DIR>/devices.yaml` and derives/canonicalizes target devices. `entries.py` loads/updates existing entries and refreshes their index rows. `backfill.py` previews and applies device backfills under the entry lock. `guides.py` validates and fetches guide URLs, extracts readable plain text, loads stored guides and saves non-overwriting guide files under the entry lock. `contents.py` lists entry folders and resolves allowlisted media files using safe filesystem paths without database access.
- **Logos:** `logos.py` reads platform and device logos from `<ARCHIVE_ROOT>/_logos/` on demand and maps them to normalized names; see section 10.
- **Index:** SQLite schema v9 on a local volume (never on NFS) with `entries` and `entries_fts` (FTS5 over title, platform, kind, tags, notes, folder name and target_device). Rebuilt from `meta.yaml` on startup by `scanner.py` and updated incrementally after categorization or guide saves. Schema v7 added `jobs.guide_url` and `entries.has_guide`; schema v8 adds `jobs.category_target_device`; schema v9 adds `jobs.items` for per-URL download state. Guide text stays on the filesystem. The filesystem remains the source of truth.
- **Deployment:** Docker Compose, volumes `/config`, `/archive`, optional `/usb`; aria2 runs as a sidecar sharing `/archive`. The aria2 instance must be dedicated exclusively to retro-archive: on worker startup, active/waiting GIDs not referenced by any queued/running job are force-removed, so sharing aria2 with other clients or downloads would remove their untracked transfers.

## 7. Ingest

`POST /api/inbox` with JSON body:

```json
{
  "url": "https://example.org/file.7z",
  "title": "optional",
  "note": "optional",
  "guide_url": "https://example.org/getting-started/",
  "force": false,
  "platform": "Amiga",
  "kind": "device_image",
  "group": "11_Device_Images",
  "target_device": "Pi400"
}
```

- No login and no API token; access is controlled by the reverse proxy or LAN/VPN.
- `url` is one `http`, `https` or `ftp` URL with a host, one `magnet:?xt=urn:btih:...` BitTorrent magnet URI (at most 8192 characters, non-empty valid `btih` `xt` parameter), one direct `http`, `https` or `ftp` URL whose path ends in `.torrent`, or newline-separated `http`/`https`/`ftp` URLs for one multi-file job (blank lines ignored, each URL at most 2048 characters, at most 500 URLs); invalid payloads return `422`. Magnets and `.torrent` URLs are single-URL jobs only and are rejected when combined with other URLs or lines. `urls` is an optional JSON array alternative to `url`; provide `url` or `urls`, not both, and duplicate URLs within one request return `422`. `force` is an optional boolean defaulting to `false`. `title`, `note` and classification fields are optional and trimmed; for multiple URLs `title` is required and must be a safe, scanner-visible folder segment (1-150 characters, no leading `_`/`.`), becoming the staging folder and entry folder; an existing `_inbound/<title>` folder returns `409`. `guide_url` is optional and must be a valid HTTP(S) public guide URL according to section 5.1 when present.
- `platform`, `kind` and `group` are optional classification fields. They must be provided all together or left all empty; partial or invalid selections return `422`. `platform` follows the single safe segment rules in section 8; `kind` and `group` use the fixed taxonomy values. `target_device` is optional, trimmed, at most 100 characters without control characters, and only allowed together with all three classification fields; otherwise the request returns `422`. It is canonicalized against `devices.yaml` during categorization and overrides automatic device derivation.
- A valid request queues one download job and returns `202` with the job object. The object includes `files`, a list of paths relative to `_inbound/`; it is populated when the job reaches `done` and empty otherwise. It includes `url` (first URL) and `urls` (all URLs in order). It also includes `guide_url` (empty when none), `platform`, `kind` and `group` (the chosen category intent or `null`), `target_device` (the optional explicit device override or `null`), `category_status` (`pending`, `done`, `failed` or `null`), `category_path` and `category_error`.
- For multi-URL jobs all files are downloaded sequentially into one `_inbound/<title>/` folder; after all URLs succeed the folder is the single top-level result and is categorized as one entry. `source.url` in the resulting `meta.yaml` is `null` for multi-URL jobs. A single magnet or `.torrent` URL job produces the torrent's top-level folder in `_inbound/`, which is categorized as one entry with the magnet/torrent URL kept as `source.url`; torrents producing multiple top-level items require manual categorization. The sidecar disables seeding (`seed-time=0`) and `.torrent` metadata files (`bt-save-metadata=false`), and follows direct `.torrent` URLs in memory (`follow-torrent=mem`).
- When classification fields are present, a successful download is moved and indexed automatically using the section 8 rules; `category_path` receives the relative archive path. If categorization fails, the download stays `done`, `category_status` is `failed`, `category_error` describes the problem and the item remains in `_inbound/` for manual categorization. A single URL is expected to produce one file; a multi-URL job produces one `<title>` folder; zero or multiple top-level results are not guessed and mark categorization as failed for manual handling.
- A supplied `guide_url` is stored on the job and follows the download through automatic or manual categorization; the entry receives the guide URL even if fetching the text fails, and the entry page offers a retry.
- Web download form: `POST /downloads` accepts the same `url` (a multiline textarea, one URL per line), `guide_url`, `title`, `note`, `force` and optional `platform`, `kind`, `group`, `target_device` form fields. The target device field offers configured and indexed devices as suggestions and follows the same validation and all-or-nothing rule as the API. The **Download again** checkbox maps to `force` and follows the same duplicate rules as the API: it only re-queues a URL whose existing job is `done`, while active jobs still return `409`. A valid request queues one job and redirects `303` to `/?queued=<id>#downloads`. Invalid input returns `400`, a staging-folder conflict returns `409` and a duplicate returns `409`, all rendering the landing page with the error and retained form values. The landing page shows the classification target and outcome on the job list and indicates multi-URL jobs with their URL count.
- **iPhone:** a Shortcut in the share sheet ("Get Contents of URL", method POST, JSON body).
- **Optional mail fallback:** IMAP poller. Every body line starting with `http://`, `https://` or `ftp://` is a link. The subject is an optional title.
- Duplicate URLs return `409` with the existing job id: `{"detail": "duplicate url", "job_id": <id>}`. Every URL of a multi-URL request is checked: `queued` and `running` jobs always block, even with `force: true`; a `done` job blocks unless `force: true`, which queues a new job and leaves the finished job untouched. After `failed` or `cancelled`, the URL may be submitted again.

## 8. Inbound workflow

1. An item lands directly in `_inbound/` (download or import). The app ensures `_inbound/` exists on startup, before accepting a download job and when listing inbound items; if it is missing at runtime, it is recreated on demand and creation failures are logged without blocking listing or queueing. `/inbound` lists direct children with size, modification age (UTC mtime) and source. `.aria2` control files, `.DS_Store`, `@eaDir`, `#recycle`, symlinks and files reported by active aria2 jobs are hidden and cannot be categorized; while a multi-URL job is running its whole `<title>` staging folder is hidden and protected. Other names starting with `_` or `.` are listed and may be categorized.
2. For a download, the newest `done` job whose `files` contains the item path or a path below it supplies `source.url`, and its `title` and `note` provide the initial values when non-empty. For multi-URL jobs `source.url` is `null`; the folder `<title>` carries all files as one entry. Its optional `guide_url` is carried into `getting_started` with `file: null`; manual categorization triggers the same best-effort guide fetch as automatic categorization. Imports have `source.url: null`, a title from the entry name and empty notes.
3. The user picks `platform`, `kind` and the target group. `platform` is a single safe folder segment (no separators, traversal or reserved names); if it matches an existing indexed platform case-insensitively, the existing spelling is reused, otherwise the trimmed input is kept. `kind` is one of collection, game, roms, device_image, emulator, magazine, metadata, book, documentation, tool, music, video, photos, savegame, other; the group is one of the fixed taxonomy groups. An optional `target_device` field on the inbound form accepts a trimmed value up to 100 characters without control characters (configured device aliases are canonicalized).
4. Target path is `<group>/<platform>/<entry name>`. A folder is moved with its contents; a single file is wrapped into a folder named after its stem and keeps its original filename. The entry name is derived from the folder name or file stem with leading `_`, `.` and spaces removed so the scanner indexes it; if the result is empty or still not a valid scanner-visible segment, categorization fails without moving anything. Moves never overwrite an existing target: a conflict is reported and nothing is moved.
5. The app writes `meta.yaml` (schema 1) atomically in the entry folder. Defaults: `title` from the matched job or the entry name; `platform`, `kind`; `target_device` is the explicit inbound override when supplied, otherwise derived from the section 5 device rules for `kind: device_image`, otherwise `null`; `packaging` is `folder` for folders, `archive` for `.zip`, `.7z` or `.rar`, `image` for `.iso` or `.img`, otherwise `file`; `needs_extract: false`; `size_bytes` from the item; `source.url` and `source.added` (current UTC date); `getting_started` when the source job has `guide_url` (URL plus `file: null`); `tags: []`; `usb: false`; `duplicate_of: null`; `notes`. Unknown keys in an existing valid `meta.yaml` are preserved; an invalid `meta.yaml` aborts before any move.
6. After the move the index is updated for that entry. If writing `meta.yaml` fails, the move is rolled back where possible and the failure is reported. Index update failures are logged; the next startup rebuild recovers the index.
7. Automatic categorization from a download job uses the same defaults and move rules when the job finishes: the classification chosen at submission is the explicit user action that permits writing `meta.yaml`, and the item waits in `_inbound/` until that move. The job's optional `target_device` is passed as the explicit override and wins over derivation. Only a single top-level downloaded result is categorized; failures remain in `_inbound/` with the job error visible.
8. Device configuration lives in `<CONFIG_DIR>/devices.yaml`:
   ```yaml
   devices:
     - name: MiSTer
       aliases: [mister]
     - name: Pi400
       aliases: [pi400, pi 400]
     - name: The A1200
       aliases: [thea1200, a1200]
   ```
   Matching is case-insensitive over Unicode alphanumerics only. Path level 2 must match a name/alias exactly; entry name, title and source URL match when they contain a name/alias, preferring the longest alias. Missing, symlinked, unreadable or malformed files and invalid/duplicate device entries are logged and ignored without failing categorization, previews, search or UI requests.

Device image backfill is an explicit two-step `/archive` action:

- **Preview** scans entry folders from the filesystem, selects `kind: device_image` entries with empty/missing `target_device`, and shows derivable suggestions, unmatched entries and unreadable `meta.yaml` errors. It writes nothing and does not update the index.
- **Apply** re-scans, then for each suggestion holds the entry lock, re-reads `meta.yaml`, skips entries whose kind or non-empty `target_device` changed, and writes only `target_device` atomically while preserving unknown keys. Successful writes refresh that index row immediately; per-entry read/write errors are reported and do not abort remaining entries. Startup and Rescan never derive or write `target_device`.

## 9. Search

- FTS5 over title, platform, kind, target_device, tags, notes and folder name. Prefix search: each word token becomes a quoted prefix term and all terms are ANDed.
- An empty query lists all indexed entries. Optional exact filters for platform, kind and target_device.
- Results include title, platform, kind, target_device, tags, notes, folder name, path and `has_guide`; ordered by BM25 relevance for queries or by title for browsing, with limit (default 50, max 200), offset and total. Archive and search cards link to `/archive/entry` and show `Guide`/`No guide`.
- The `/search` page updates results through `/partials/search` without reload, offers platform, kind and device selects (device options come from indexed values) and Previous/Next pagination. `/archive` and `/search` show a device badge when `target_device` is set.
- The `/archive` page shows the indexed catalog: groups by top-level group and platform with entry counts and accumulated `size_bytes`, plus entries ordered by group, platform and title (50 per page, Previous/Next). Every group overview card links to `GET /archive?group=<group>#archive-entries`, which filters entries and pagination to the exact `<group>/` path prefix, marks the active group, scrolls to the entries section and offers an **All entries** reset link; empty groups show `No entries in this group.` Group overview counts remain global. Its **Rescan** button runs `scanner.rebuild_index` in a background task; while running, the panel polls `/partials/archive` via HTMX and then displays the indexed entry count. Rescan, HTMX polling and **Preview device backfill** / **Apply** preserve the active group with form fields or query parameters. No JSON endpoint is added. The backfill controls run the explicit backfill rules in section 8 and render preview/apply results in the same panel.

## 10. Logos

- Platform and device logos are user-provided files in the archive, never bundled in the repository or container image: `<ARCHIVE_ROOT>/_logos/platforms/<name>.<ext>` and `<ARCHIVE_ROOT>/_logos/devices/<name>.<ext>`. `_logos/` starts with `_` and is therefore skipped by the scanner.
- Supported formats and priority for the same normalized name: `.svg` > `.webp` > `.png` > `.jpg`/`.jpeg`; lower-priority duplicates are ignored and logged. Matching normalizes names like device matching in section 8 (Unicode casefold, alphanumeric characters only), so `Atari ST`, `atari_st` and `atari-st.png` match. For devices, configured canonical names and aliases from `<CONFIG_DIR>/devices.yaml` resolve to the same logo; devices without a config entry match by direct normalized filename.
- Missing directories, unreadable files, symlinks, names starting with `_` or `.` (plus `@eaDir` and other ignored names), unsupported extensions and non-regular files are logged or ignored without failing page requests.
- Logos are read from the filesystem on demand; no database schema, index table or `meta.yaml` field is added. `GET /logos/{kind}/{name}` (`kind` = `platform` or `device`) serves only catalog-resolved files from those directories with `image/svg+xml`, `image/webp`, `image/png` or `image/jpeg`, `Cache-Control: no-cache`, `X-Content-Type-Options: nosniff` and a restrictive `Content-Security-Policy` including `sandbox`. Unknown kinds, unknown names, traversal attempts and missing files return `404`.
- `/archive` shows platform logos in the group overview, group headings and entry cards (large at the bottom right of each entry) and device logos on device badges; `/search` shows platform logos next to the platform metadata and device logos on device badges when `target_device` is set. Missing logos render no image and keep plain text; JSON API responses are unchanged.

## 11. USB mirror (Windows)

- One-shot manual mirror of `ARCHIVE_ROOT` to an exFAT USB drive on Windows with `scripts/usb-mirror.ps1` (PowerShell 5.1) and `scripts/usb-mirror.cmd` (starter); no WSL, Bash or rsync.
- The container image bundles both scripts; on startup the app synchronizes them into `<ARCHIVE_ROOT>\_tools\` (creating the directory, writing only missing or changed managed files atomically, never touching other files in `_tools`, skipping symlinks and non-file destinations, and logging warnings without failing startup). The two managed script files are overwritten on updates, including local edits. Default source is the parent folder of the script; `-Source <path>` overrides it. `-Drive` takes a drive letter. When `-Drive` is omitted, eligible local drives are read from `Win32_LogicalDisk` with a server-side filter for `DriveType` 2 (removable) and 3 (fixed) only, so network drives (`DriveType` 4) are never read; `$env:SystemDrive` and the source drive are hidden. Marker presence is probed for the eligible drive letters first; when exactly one drive has the marker, only that drive's volume details are queried and shown with its letter preselected. With zero or multiple marker drives, the details of all eligible drives are queried and shown. The list shows letter, volume name, filesystem, size, free space and marker presence; when exactly one listed drive has the marker, its letter is preselected and Enter accepts it. No eligible drive prints `No eligible local drives` and exits 1. `-Marker` is a simple file name defaulting to `.retro-archive-usb` in the drive root. `-TargetFolder` is a simple folder name defaulting to `RetroArchive`, with no path separators, wildcards, `..`, trailing dot/space, or reserved Windows device names (`CON`, `PRN`, `AUX`, `NUL`, `COM1`-`COM9`, `LPT1`-`LPT9`). The mirror target is `<DriveRoot>\<TargetFolder>`; the marker stays in the drive root. The `.cmd` starter pauses at the end so output and errors remain visible.
- Checks before every write: source folder exists, drive exists, marker exists as a file in the drive root, and the source contains `_inbound` or at least one entry with `meta.yaml`; otherwise abort without changes. When the marker is missing on the selected drive, the script asks `Marker file not found: <path>. Create it? (y/N)` (default `N`) only after the source, drive and target checks pass; only `y` creates an empty marker file in the drive root with `CreateNew` without overwriting an existing path, while `N` or a non-file marker path aborts with the refusal. The archive source scan for entry selection, source-populated validation and delete safety is computed once per run and reused. The script refuses to run when the target folder is on the same drive as the source (`Path.GetPathRoot`, case-insensitive) or when source and target paths are equal, nested or overlapping. `-Delete` additionally refuses when the source looks empty (no `meta.yaml` entries and an empty `_inbound`).
- Default is a dry-run with `robocopy /L`, output summary and prompt `Apply? (y/N)`; the real run starts only on `y`. `-Apply` skips only that first question, never the checks. The target folder is created if missing only on the real run, never during the dry-run.
- `-Delete` switches robocopy from `/E` to `/MIR` inside the target folder only; it first shows a `/MIR /L` deletion preview and asks a second confirmation, also when `-Apply` is set. Without `-Delete`, nothing is deleted. Nothing outside `<DriveRoot>\<TargetFolder>` and never the marker in the drive root is deleted.
- robocopy options: `/E` or `/MIR`, `/FFT`, `/XJ`, `/R:1`, `/W:1`, `/DCOPY:T`, `/COPY:DAT`, `/NP`, `/XD` and `/XF <marker>`. `/E` and `/MIR` run against destinations below `<DriveRoot>\<TargetFolder>`. `/XD` is built at runtime. `@eaDir` is passed as a bare name so it is excluded at every level in full and `-UsbOnly` jobs. At the archive root only: full paths of every direct child of `ARCHIVE_ROOT` whose name starts with `_`, and root `#recycle`. At the USB drive root, `<DriveRoot>\System Volume Information` and `<DriveRoot>\$RECYCLE.BIN` remain in the exclude list by full path for every job (harmless outside the target folder). Other nested directories inside entries (e.g. `__MACOSX`, `_extras`, nested `#recycle`) are not excluded. No symlinks/junctions; marker is never overwritten or deleted. Exit codes 0 to 7 are success, 8 or higher is a failure with non-zero script exit.
- `-UsbOnly`: collect entry folders (recursively through group/platform levels, skipping ignored dirs, reparse points and content below entries) whose top-level `meta.yaml` contains the simple text `usb: true`; copy only those entry folders to `<DriveRoot>\<TargetFolder>\<RelativePath>`. No matches prints a message, exits 0 and does not delete anything. With `-Delete`, `/MIR` applies only to selected entry targets inside the target folder.

## 12. Configuration (ENV)

| Variable | Default | Meaning |
|---|---|---|
| `ARCHIVE_ROOT` | `/archive` | archive root inside the container |
| `CONFIG_DIR` | `/config` | index DB, logs, backups |
| `ARIA2_RPC_URL` | `http://aria2:6800/jsonrpc` | aria2 endpoint |
| `ARIA2_SECRET` | empty | aria2 RPC secret |
| `HEALTHCHECK_URL` | empty | optional ping URL |
| `PUID` / `PGID` | `1000` | runtime user |
| `TZ` | `Europe/Berlin` | timezone |
| `LOG_LEVEL` | `INFO` | log level |

## 13. Migration

- Existing collections are listed in a spreadsheet kept outside the repo and converted to `migration-plan.csv` (source path, target path, platform, kind).
- Step 1: copy from the source machines into `_inbound/` (rsync/robocopy, nothing is deleted at the source).
- Step 2: categorize, large collections first.
- Every move script has a dry-run mode and writes a log.

## 14. Open points

- Audit existing `02_Games/DOS_WIN` entries for modern Windows content later (for example `Transformers Devastation`, `Fan Games`); platform naming is documented in section 4: `DOS_WIN` is retro DOS through Windows 98, `Windows` is modern Windows, `Atari ST` and `GameCube_Wii` stay as written, and no bulk level-2 rename is planned.
- Later: file-level metadata, ROM dedup, MiSTer-specific views.

## 15. Changelog

- v0.50: new top-level group `92_Event_Photos` for photos of retro fairs and community meetups with entry kind `photos`; entries use `<group>/Fairs/<entry>` or `<group>/Meetups/<entry>` (typically event plus year), and private retro photo collections or general non-event photos stay out of scope.
- v0.49: entry contents performance: listings collect names/types without stat-ing every child, filter/sort/paginate, and stat only the requested page; a disposable in-memory LRU scan cache keyed by directory identity/mtime/size invalidates on directory changes; large-folder scans run in a background thread with a 2-second page wait and a pending message instead of blocking the event loop, and the cache is cleared on app shutdown.
- v0.48: new top-level group `54_Documentation` for retro books, manuals and documentation about computers and games, with entry kinds `book` and `documentation` (existing `magazine` remains for retro magazines); entries use `<group>/<platform>/<entry>` where level 2 is the subject platform or `General`, and general non-retro books/documentation stay out of scope.
- v0.47: documentation clarification: the aria2 instance must be exclusive to retro-archive because startup removes every active/waiting download not tracked by queued/running jobs; `91_media` is limited to retro-game videos (intros, trailers) and game music (soundtracks), excluding films, series and concerts; contents-browser playback stays read-only and inline for allowlisted audio/video.
- v0.46: entry contents listing and media resolution hide only `.DS_Store`, `@eaDir`, `#recycle`, `meta.yaml`, symlinks and special files; other `_`/`.`-prefixed names and subfolders such as `_Soundtrack/_bonus.mp3` are browsable and playable, while entry paths keep existing validation.
- v0.45: aria2 transport errors during status polling and startup reattach retry `tellStatus` every 10 seconds for up to 5 minutes before the job is marked failed; partial data and `.aria2` control files are preserved, non-transport RPC errors fail immediately, and GID cleanup still follows exhausted retries.
- v0.44: startup orphan cleanup: the worker inspects `aria2.tellActive`/`tellWaiting` and force-removes GIDs not referenced by any queued/running job (keeping `followedBy` children of tracked GIDs), preventing restored aria2 sessions from continuing untracked downloads or running parallel jobs after an app restart.
- v0.43: BitTorrent `followedBy`: aria2 creates a child GID for the actual torrent after downloading magnet metadata or a `.torrent` URL; the runner now detects `followedBy` in lean status polling, switches the item to the single child GID, persists it for recovery/active-inbound checks, and ignores the metadata parent's completion instead of marking the job done early. Multiple followed GIDs fail the job explicitly.
- v0.42: aria2 RPC reliability for large torrents: RPC timeout raised to 120 seconds and timeout details name the exception class; progress polling requests only status/byte fields via `tellStatus` keys and fetches the full file list on completion; transport/RPC errors cancel the known GID with `forceRemove`, stop remaining URLs of the job, and pause the worker while a pending cleanup retry is outstanding.
- v0.41: direct `.torrent` URLs: `http`, `https` and `ftp` URLs whose path ends in `.torrent` are accepted as single-URL BitTorrent jobs (rejected in multi-URL jobs), passed to aria2 with `follow-torrent=mem`, `seed-time=0` and `bt-save-metadata=false`; the fetched torrent is followed in memory without saving `.torrent` files or seeding, and its top-level folder is categorized as one entry with the URL kept as `source.url`.
- v0.40: single-URL BitTorrent magnet downloads through the existing aria2 sidecar: `magnet:?xt=urn:btih:...` is validated (8192 max, valid `btih`), rejected in multi-URL jobs, downloaded with `seed-time=0` and `bt-save-metadata=false` (no seeding or `.torrent` metadata; no published BT ports), and its top-level torrent folder is categorized as one entry with the magnet stored as `source.url`.
- v0.39: multi-URL download jobs: `POST /api/inbox` and the web form accept newline-separated URLs or a JSON `urls` array; multiple URLs require a safe `title` folder name and download sequentially into one `_inbound/<title>/` staging folder, which is hidden and protected while running and categorized as one entry (`source.url: null`). Schema v9 adds per-URL `jobs.items` state for progress, recovery and duplicate checks across every URL; any failed URL leaves completed files in the staging folder, marks the job failed and skips automatic categorization. The web URL field is a multiline textarea and the job list shows multi-URL counts.
- v0.38: platform naming clarification: canonical modern Windows label stays `Windows` (supersedes the `Windows 11` wording of v0.36); `DOS_WIN` covers retro DOS through Windows 98, `Atari ST` and `GameCube_Wii` stay as documented, no platform-folder rename is planned, and auditing `02_Games/DOS_WIN` modern content is deferred.
- v0.37: `/archive` group overview links keep the group filter and add an `#archive-entries` anchor so clicking a group scrolls to the filtered entries section; the All entries reset link uses the same anchor.
- v0.36: document canonical platform names: `DOS_WIN` covers retro DOS through Windows 98, `Windows 11` was slated as modern Windows (superseded by v0.38), `Atari ST` is canonical as written, and `GameCube_Wii` denotes combined GameCube/Wii emulator content to avoid a separate multiplatform label.
- v0.35: new top-level group `85_PC_Mods` for PC game mods and mod collections as entries directly under the group with `platform: Windows`, kept separate from `83_Tools_PC_Games`.
- v0.34: new topic-specific top-level software groups `51_BBS`, `52_Sound` and `53_Graphics`; entries live under `<group>/<platform>/<entry>` with the actual target platform (e.g. `Windows`) and `81_Misc_Emulators` remains for emulators/emulator-related tools.
- v0.33: `/archive` group overview cards link to a `<group>/`-prefix group filter with active state, All entries reset and group-preserving pager/HTMX/Rescan/backfill requests. `/archive/entry` adds a paginated read-only contents browser (breadcrumbs, folders, files, ignored/symlink/meta.yaml filtering). Allowlisted audio/video files open an inline player and are served via `GET /archive/file` with safe paths, MIME allowlist, inline disposition, nosniff, `GET`/`HEAD` and byte ranges; no transcoding.
- v0.32: new top-level group `84_PC_Savegames` for personal PC savegames under `<group>/Windows/<entry>` with entry kind `savegame`; one representation per savegame entry, separate from games, tools, software and media.
- v0.31: new top-level group `91_media` for curated music and video media with `Music` / `Video` level-2 folders and entry kinds `music` and `video`.
- v0.30: new top-level software groups `82_System_Software` (OS, firmware, AI and general utility software; never games) and `83_Tools_PC_Games` (mods, tools and utilities for modern Windows 10+ PC games, explicitly not retro `DOS_WIN`/Windows 95/98/DOS content); 83 entries live directly under the group without a platform folder.
- v0.29: download form and `POST /api/inbox` accept an optional `target_device` together with complete `platform`/`kind`/`group` classification; schema v8 stores `jobs.category_target_device`, the worker passes it as the explicit override to categorization (canonicalized via `devices.yaml`, winning over derivation), and the job list shows it in the classification target.
- v0.28: per-entry getting started guides are stored as plain text in a new non-overwritten file inside the entry folder with `getting_started.url/file/added` in `meta.yaml`; `/archive/entry` shows details and guide text, archive/search cards link there and show guide badges, `/archive/guide/fetch` extracts editable preview text from public HTTP(S) pages and `/archive/guide` saves reviewed or manually pasted text. Download form and `POST /api/inbox` accept an optional `guide_url` carried through categorization with best-effort fetch that never fails the job; schema v7 adds `jobs.guide_url` and `entries.has_guide`.
- v0.27: the landing page shows the four summary cards in one row on wide viewports, places the download form and the compact, internally scrollable latest downloads side by side, and anchors `/#downloads` to the downloads section.
- v0.26: `/archive` entry cards show the platform logo large at the bottom right in a footer next to the edit action; group overview cards keep only the small platform logo next to the platform name.
- v0.25: platform and device logos are read from `<ARCHIVE_ROOT>/_logos/platforms` and `<ARCHIVE_ROOT>/_logos/devices` (SVG/WebP/PNG/JPEG, normalized name matching plus device aliases from `devices.yaml`, no repo assets or DB changes); `GET /logos/{kind}/{name}` serves matched files with safety headers, and `/archive` + `/search` show logos in groups, headings and entry badges without changing text-only fallbacks.
- v0.24: device images derive missing `target_device` from configurable `<CONFIG_DIR>/devices.yaml` (canonical names/aliases, path folder then entry/title/URL) during inbound/auto categorization with an optional inbound override; schema v6 adds `target_device` to FTS5 and copies existing index rows, `/search` adds an exact device filter and both archive/search show device badges; `/archive` offers explicit preview/apply device backfill that writes only missing `target_device` values and preserves unknown keys.
- v0.23: `/inbound` hides only `.aria2`, `.DS_Store`, `@eaDir` and `#recycle` (plus symlinks and active downloads), so items with leading `_` or `.` are listed and categorizable; target entry names strip leading `_`, `.` and spaces and reject empty results. The web download form adds a **Download again** (`force`) checkbox with the same `done`-only re-download rules as the API. The build workflow logs only webhook HTTP status, `updated` and `failed`; `updated=0` is a warning, while non-200 or `failed > 0` fails.
- v0.22: USB mirror filters local `Win32_LogicalDisk` drives server-side (`DriveType` 2/3), probes the marker before querying volume details and queries only the marker drive when unique, and asks before creating a missing marker file (`Create it? (y/N)`, default `N`) after source/target checks.
- v0.21: `/archive/edit` allows changing `platform`; a real platform change moves the entry folder to the new platform folder (case-insensitive reuse of existing spellings, conflict-safe, rollback on meta write failure) and refreshes the index for the new path.
- v0.20: failed and cancelled download jobs can be dismissed from the landing page (`POST /jobs/{id}/dismiss`); only the job row is deleted, active/done jobs and files are untouched, and non-HTMX posts redirect back to the downloads section.
- v0.19: `_inbound/` is ensured on demand (startup, before download enqueue, and when scanning inbound items) so a runtime removal is healed automatically; creation failures are logged without blocking queueing or listing.
- v0.18: aria2 download options set `file-allocation=none` per request so downloads into NFS/SMB/share mounts without `fallocate` support do not fail with aria2 error 17; no preallocation, existing no-overwrite/auto-rename rules stay unchanged.
- v0.17: download web form on `/` (`POST /downloads`) and optional all-or-nothing classification fields (`platform`, `kind`, `group`) on the form and `POST /api/inbox`; schema v5 stores category intent/outcome on jobs and the worker auto-categorizes the single downloaded result after `done`, records path or error, leaves failed categorizations in `_inbound/` and retries pending work after restart.
- v0.16: container image bundles the USB mirror scripts and the app synchronizes them into `<ARCHIVE_ROOT>\_tools\` on startup (managed files updated atomically, other files preserved, sync errors non-fatal).
- v0.15: USB mirror writes below `<DriveRoot>\<TargetFolder>` (default `RetroArchive`) with reserved Windows device name validation, apply-only target creation, disjointness checked against the target folder, and `/MIR` limited to the target folder; omitted `-Drive` lists local fixed/removable drives from `Win32_LogicalDisk`, hides network/system/source drives and preselects a unique marker drive; `.cmd` pauses at the end.
- v0.14: USB mirror excludes bare `@eaDir` at every level in full and `-UsbOnly` jobs; underscore directories and `#recycle` remain archive-root only.
- v0.13: USB mirror review fixes: root-only runtime underscore excludes plus drive-root system directories, same-drive/overlap refusal, and one cached archive source scan reused across preview/apply.
- v0.12: favicon in the header brand; `/archive/edit` metadata editing with read-only taxonomy path/source and preserved unknown keys; case-insensitive reuse of existing platform spellings during categorization; open-point docs refreshed.
- v0.11: new top-level group `07_Metadata` and entry kind `metadata` for databases, dumps and metadata about games.
- v0.10: index rebuild preserves existing entries when `ARCHIVE_ROOT` is missing or unreadable (rescan reports `archive root not available, index kept`); Phase 3 Windows USB mirror with PowerShell/robocopy script, dry-run default, marker/source checks, `-Apply`, `-Delete` preview and second confirmation, `-UsbOnly`.
- v0.9: archive overview page `/archive` grouped by top-level group/platform with entry counts and accumulated sizes, paginated entries, navigation/start-page link, and background Rescan with HTMX polling and indexed count.
- v0.8: Phase 2 categorize and search: schema v4 `entries`/`entries_fts` index, `sidecar.py` with atomic `meta.yaml` reads/writes preserving unknown keys, startup rebuild and incremental indexing, inbound listing/categorization with conflict-safe moves and metadata/source defaults, FTS5 prefix search with filters and pagination, HTMX pages `/inbound` and `/search`; `packaging: file` for other single files.
- v0.7: schema v3 stores per-job result `files` as safe paths relative to `_inbound/`; `force` allows re-downloading `done` URLs while active duplicates still return `409`; human-readable byte sizes in the job list; pinned aria2 compose image tracked by Renovate.
- v0.6: Phase 1 download MVP: aria2 JSON-RPC client, `jobs` table (schema v2) with single worker and recovery, open `POST /api/inbox` (no token), duplicate `409` with `job_id`, direct downloads into `_inbound/` without overwriting, and job status list with locally vendored HTMX 2.0.11.
- v0.5: document `LOG_LEVEL` in the ENV table.
- v0.4: landing page badge reflects live state (database reachable, archive folder present and writable) as `ok` or `degraded`.
- v0.3: minimal landing page at `GET /`; static files served under `/static`.
- v0.2: plain `sqlite3` index layer instead of SQLAlchemy/Alembic (schema version in `schema_meta`); scanner skips `_*` and `@eaDir`.
- v0.1: initial draft.
