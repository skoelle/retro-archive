# SPEC: retro-archive

Normative source of truth for behavior. Status and decisions live in `PLAN.md`, rules for agents in `AGENTS.md`.

## 1. Purpose

Self-hosted service (one container, one Python process) that:

- accepts download links (iPhone share sheet, optional mail) and downloads them via aria2 into `_inbound/`,
- lets the user categorize inbound items into a fixed folder taxonomy,
- keeps a searchable catalog of the retro archive (collections, games, ROM directories, device images, emulators),
- mirrors the archive on demand to an exFAT USB disk.

Retro content only. Movies, music and other media are out of scope.

## 2. Principles

1. **The filesystem is the single source of truth.** SQLite is a disposable index, rebuildable at any time by scanning for `meta.yaml`.
2. **Never extract archives.** zip, 7z, rar, iso and img stay as they are.
3. **Never delete user data.** Duplicates are flagged, not removed.
4. **Folder level first.** Metadata is per entry folder, not per file.
5. **No login in the app.** Access is limited to the LAN/VPN; the inbox API uses a static token.

## 3. Non-goals (phase 1)

- ROM-level scanning, dedup, No-Intro/Redump matching.
- Per-file metadata.
- Launching emulators.
- Non-retro media.

## 4. Directory taxonomy

The numeric prefixes are real folder names (on the NAS and on the USB disk). Gaps are intentional, so new top-level groups can be inserted later.

```
<ARCHIVE_ROOT>/
  _inbound/            new, uncategorized items (downloads, imports)
  01_Collections/      large curated packs, grouped by computer/system
  02_Games/            games, grouped by console
  04_RomsDirs/         raw ROM directories
  11_Device_Images/    images and packs per target device
  81_Misc_Emulators/   emulators and misc tools
```

Rules:

- Level 2 is the platform or device (e.g. `Atari ST`, `Amiga`, `DOS_WIN`, `Dreamcast`, `MiSTer`).
- An **entry** is a folder that contains `meta.yaml`. Everything below it is opaque: a folder with thousands of files is one index row.
- Folders starting with `_` (for example `_inbound`, `_workbench`) and metadata folders such as `@eaDir` are not entries and are skipped by the scanner.
- A lone archive or image is wrapped into a folder of the same base name when it is categorized.
- Original names are kept. The app never renames user files.

## 5. meta.yaml (per entry folder)

```yaml
schema: 1
title: "Example Collection 2024.10"
kind: collection        # collection | game | roms | device_image | emulator | magazine | tool | other
platform: Amiga         # computer or console
target_device: null     # e.g. MiSTer, Batocera
packaging: archive      # folder | archive | image
needs_extract: false
size_bytes: 4294967296
source:
  url: https://example.org/file.7z
  added: 2026-12-24
tags: [amiga, mister]
usb: false              # include in USB mirror
duplicate_of: null      # relative path, informational only
notes: ""
```

- Unknown keys are preserved on write.
- Optional keys may be missing.
- The app only writes `meta.yaml` on explicit user action (categorize, edit).

## 6. Components

- **API:** FastAPI. **UI:** Jinja2 + HTMX, mobile-first, no build step.
- **Downloader:** aria2 via JSON-RPC (HTTP and FTP; archive.org via direct links).
- **Queue/worker:** DB-backed queue, statuses `queued`, `running`, `done`, `failed`, `cancelled`.
- **Index:** SQLite with FTS5 on a local volume (never on NFS). Rebuilt by `scanner.py`.
- **Deployment:** Docker Compose, volumes `/config`, `/archive`, optional `/usb`.

## 7. Ingest

`POST /api/inbox` with header `X-Token`:

```json
{"url": "https://example.org/file.7z", "title": "optional", "note": "optional"}
```

- **iPhone:** a Shortcut in the share sheet ("Get Contents of URL", method POST, JSON body).
- **Optional mail fallback:** IMAP poller. Every body line starting with `http://`, `https://` or `ftp://` is a link. The subject is an optional title.
- Duplicate URLs already queued or done are answered with `409` and the existing job id.

## 8. Inbound workflow

1. An item lands in `_inbound/` (download, or import from a PC).
2. The UI lists inbound items with size, source and age.
3. The user picks `platform`, `kind` and the target group. The app wraps single files in a folder, moves it into the taxonomy and writes `meta.yaml`.
4. The index is updated.

Moves never overwrite an existing target. A conflict is reported and nothing is moved.

## 9. Search

FTS5 over title, platform, kind, tags, notes and folder name. Prefix search, filters for platform and kind. Target: instant results for tens of thousands of entries.

## 10. USB mirror

- exFAT disk, attached on demand and started manually (script first, UI button later).
- `rsync -rt --delete --size-only` (exFAT has no permissions or owners).
- Safety: the mirror only runs if the mount point check passes and a marker file exists on the disk, so a missing disk is never "synced" empty.
- Scope: the whole archive or only entries with `usb: true` (decided later).

## 11. Configuration (ENV)

| Variable | Default | Meaning |
|---|---|---|
| `ARCHIVE_ROOT` | `/archive` | archive root inside the container |
| `CONFIG_DIR` | `/config` | index DB, logs, backups |
| `INBOX_TOKEN` | empty | static token for `/api/inbox` |
| `ARIA2_RPC_URL` | `http://aria2:6800/jsonrpc` | aria2 endpoint |
| `ARIA2_SECRET` | empty | aria2 RPC secret |
| `HEALTHCHECK_URL` | empty | optional ping URL |
| `PUID` / `PGID` | `1000` | runtime user |
| `TZ` | `Europe/Berlin` | timezone |
| `LOG_LEVEL` | `INFO` | log level |

## 12. Migration (phase 1)

- Existing collections are listed in a spreadsheet kept outside the repo and converted to `migration-plan.csv` (source path, target path, platform, kind).
- Step 1: copy from the source machines into `_inbound/` (rsync/robocopy, nothing is deleted at the source).
- Step 2: categorize, large collections first.
- Every move script has a dry-run mode and writes a log.

## 13. Open points

- Where the USB disk is attached.
- Normalization of level-2 names (e.g. `DOS_WIN`).
- Phase 2: file-level metadata, ROM dedup, MiSTer-specific views.

## 14. Changelog

- v0.5: document `LOG_LEVEL` in the ENV table.
- v0.4: landing page badge reflects live state (database reachable, archive folder present and writable) as `ok` or `degraded`.
- v0.3: minimal landing page at `GET /`; static files served under `/static`.
- v0.2: plain `sqlite3` index layer instead of SQLAlchemy/Alembic (schema version in `schema_meta`); scanner skips `_*` and `@eaDir`.
- v0.1: initial draft.
