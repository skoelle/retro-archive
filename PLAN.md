# PLAN: retro-archive

Status and decision document. Behavior is defined in `SPEC.md`. Deviations are recorded in the decision log below.

## Status

- **Done:** SPEC v0.98, repository created. Phase 0 skeleton: infrastructure, app
  skeleton with plain `sqlite3` index layer, `/healthz`, tests, README, MIT license.
  Phase 0b minimal UI: landing page on `/`, retro joystick favicon, and a live status
  badge (`ok`/`degraded`) derived from the database and archive folder checks.
  Phase 1 download MVP: aria2 JSON-RPC client, `jobs` table (schema v3), single-worker
  queue with recovery, open `POST /api/inbox` with duplicate `409` and `job_id`,
  downloads directly into `_inbound/`, job status list with vendored HTMX 2.0.11,
  iPhone Shortcut docs, aria2 sidecar in the compose example.
  Follow-up before Phase 2: per-job result `files` stored as safe relative paths
  (schema v3), `force` re-download for `done` URLs, human-readable byte sizes in the
  job list, pinned aria2 image with Renovate tracking the compose example.
  Phase 2 categorize and search: schema v4 `entries`/`entries_fts` index rebuilt from
  `meta.yaml` on startup and updated after categorization, PyYAML sidecar with atomic
  writes and unknown-key preservation, FTS5 prefix search with platform/kind filters and
  pagination, inbound listing/categorization with safe moves and conflict handling,
  HTMX pages `/inbound` and `/search`.
  Follow-up: `/archive` overview grouped by top-level group and platform with entry counts
  and sizes, paginated entry list, navigation/start-page links, and background Rescan
  with HTMX polling and indexed count.
  Follow-up: index rebuild keeps the existing index when `ARCHIVE_ROOT` is missing or
  unreadable and rescan reports `archive root not available, index kept`.
  Phase 3 USB mirror: Windows PowerShell script with `.cmd` starter under `scripts/`,
  robocopy `/E` or `/MIR` with exFAT options, dry-run default, marker/source/drive
  checks, `-Apply`, `-Delete` preview plus second confirmation, and `-UsbOnly`.
  Follow-ups: favicon in the header before the brand name; `/archive/edit` metadata
  editing with index refresh, preserved unknown keys and read-only taxonomy path/source;
  case-insensitive reuse of existing platform spellings during categorization.
  USB mirror review fixes: root-only runtime underscore excludes, drive-root system
  directory excludes, same-drive/overlap guard, and one cached archive source scan;
  bare `@eaDir` excluded at every level.
  USB mirror target folder and drive selection: `-TargetFolder` (default `RetroArchive`,
  validated simple name including reserved Windows device names), destination and
  `/MIR` scope below the target folder, apply-only target creation, local drive
  enumeration from `Win32_LogicalDisk` with unique marker preselection, and a `.cmd`
  pause at the end so errors stay visible.
  USB mirror script provisioning: container image bundles `scripts/`; app startup
  synchronizes the managed `usb-mirror.ps1` and `usb-mirror.cmd` into
  `<ARCHIVE_ROOT>\_tools\` atomically, preserves other files, and logs sync errors
  without failing startup.
  Download web form and optional auto-categorization: `/` accepts URL, title, note
  and an all-or-nothing `platform`/`kind`/`group` selection; schema v5 stores category
  intent/outcome on jobs; the single worker moves one completed downloaded result,
  records path or error, leaves conflicts in `_inbound/`, and retries pending work
  after restart; `POST /api/inbox` supports the same optional fields.
  Download compatibility fix: per-request aria2 `file-allocation=none` avoids
  `fallocate` failures (aria2 error 17) on NFS/SMB/share mounts while preserving the
  no-overwrite and auto-rename safety options.
  Inbound directory recovery: `_inbound/` is ensured at startup, before every download
  enqueue, and when scanning inbound items, so accidental runtime removal heals on the
  next queue or inbound view without failing requests.
  Job list cleanup: failed and cancelled jobs can be dismissed from the landing page;
  only the failed/cancelled SQLite row is removed, active/done jobs and files are
  untouched, and updates work via HTMX partial or normal form redirect.
  USB mirror opt-out: `no_usb: true` in `meta.yaml` with schema v12 `entries.no_usb`,
  Exclude/Include UI toggles and Included/Excluded filters, default mirror skipping
  excluded entries, `-IncludeNoUsb`, and stale removal in mirror mode.
  Download job UI polish: native progress bars including indeterminate waiting state,
  current URL/position for multi-URL jobs, and reversible hide/show/restore cleanup for
  finished jobs (`jobs.hidden_at`, schema v10) that never deletes jobs or files.
  USB mirror UI toggle and filter: Exclude/Include USB buttons on entry, archive and
  search views via `POST /archive/usb` with HTMX list refresh, plus All/Included/Excluded
  USB filters in search and archive (superseded by the `no_usb` opt-out below).
  Entry contents filter/sort/download: live filename filter on the cached folder scan,
  folders-first A–Z/Z–A name sorting, HTMX partial with URL state, and attachment downloads
  for every safe file via `/archive/download`.
  USB mirror error 87 fix: robocopy uses `/COPY:DT` instead of `/COPY:DAT`, so source
  attributes that exFAT rejects no longer fail the mirror while changing file attributes.
  USB mirror drive detection: SPEC v0.22 filters local `Win32_LogicalDisk` entries in
  WMI, probes the marker before volume queries (unique marker drive only), and prompts
  to create a missing marker (default N) after source/target checks.
  Inbound hidden-prefix fix: `/inbound` hides only `.aria2`, `.DS_Store`, `@eaDir` and
  `#recycle`, lists items starting with `_` or `.`, and sanitizes target entry names by
  stripping leading `_`, `.` and spaces while rejecting empty results.
  Web download form force option: the landing-page form adds a **Download again**
  checkbox that re-queues `done` URLs while active jobs still return `409`.
  Webhook logging fix: the build workflow logs only HTTP status, `updated` and `failed`
  (never the response body or secrets); `updated=0` is a warning, while non-200 or
  `failed > 0` still fails.
  Device image target devices: configurable `<CONFIG_DIR>/devices.yaml` (canonical names
  and aliases) derives missing `target_device` during inbound/auto categorization by
  path folder, entry name, title and URL, with an optional inbound override; schema v6
  adds `target_device` to FTS5 and copies existing index rows; `/search` adds an exact
  device filter and `/archive` + `/search` show device badges; explicit `/archive`
  preview/apply backfill writes only missing `target_device` values, preserves unknown
  keys, skips changed entries and reports per-entry errors without aborting.
  Platform and device logos: archive-local `_logos/platforms` and `_logos/devices`
  files (SVG/WebP/PNG/JPEG) with normalized name matching and device alias resolution
  from `devices.yaml`; read-only `/logos/{kind}/{name}` route with safety headers;
  logos in `/archive` groups/headings/device badges and `/search` platform/device
  labels; no repo assets, DB schema or metadata changes.
  Getting started guides: per-entry plain-text guide files with `getting_started`
  metadata, non-overwriting versioned saves, safe public HTTP(S) fetch with editable
  preview and manual paste fallback, `/archive/entry` detail page with clickable
  archive/search cards and guide badges, optional `guide_url` on the download form/API
  carried through categorization with best-effort background fetch, and schema v7
  (`jobs.guide_url`, `entries.has_guide`).
  Download target device: optional `target_device` on the download form and
  `POST /api/inbox` together with complete classification; schema v8 stores
  `jobs.category_target_device`, the worker passes it as the explicit categorization
  override, and the job list shows it.
  Media taxonomy: new top-level group `91_media` with `Music` / `Video` level-2 folders
  and entry kinds `music` and `video`; curated media entries remain separate from retro
  collections, games, tools and emulators.
  Archive browsing: group overview cards link to a persistent `?group=` filter with
  All entries reset and group-aware pager/HTMX/Rescan/backfill; `/archive/entry` lists
  read-only entry contents with folder navigation and pagination, and allowlisted
  audio/video files open inline players or stream via `/archive/file` with range support.
  Multi-URL download jobs: schema v9 `jobs.items` per-URL state, multiline URL field or
  `urls` array, safe title folder as staging/entry name, sequential downloads into one
  `_inbound/<title>/` folder, active-folder hiding, per-URL duplicate checks, recovery
  that skips completed items, and failure handling that keeps completed files without
  automatic categorization.
  Single-URL magnet torrents: `magnet:?xt=urn:btih:...` validation (single-URL only,
  8192 max, valid btih), aria2 options `seed-time=0` and `bt-save-metadata=false`,
  no new container, and torrent top-level folder auto-categorization with magnet
  provenance.
  Direct `.torrent` URLs: single-URL `http(s)`/`ftp` URLs ending in `.torrent` with
  aria2 `follow-torrent=mem` in addition to no-seeding/no-metadata options.
  Torrent RPC reliability: 120-second aria2 timeout, lean `tellStatus` keys during
  polling with full file list only on completion, `forceRemove` cleanup on transport
  errors with remaining items skipped, and worker pause while cleanup retries.
  Torrent metadata follow: `followedBy` child GIDs from magnet/`.torrent` metadata are
  tracked and persisted instead of treating the metadata parent as complete.
  Startup orphan cleanup: active/waiting aria2 GIDs not referenced by queued/running
  jobs are force-removed before the worker resumes.
  Large-folder contents browsing: names/types scanned without per-file stat, only the
  visible page stat-ed, disposable in-memory LRU cache keyed by directory signature,
  background scans with 2-second wait and pending message.
  Device installations: new top-level group `12_Device_Installations` and kind
  `device_installation` with `<target_device>` as level-2 folder, required explicit
  target device, platform edit staying in place and target-device edit relocating.
  Local/Cloud overlay: optional `ARCHIVE_CLOUD_ROOT` merged with `ARCHIVE_ROOT` as one
  catalog (schema v11 locations, conflict marking, location filters/badges), atomic
  entry moves between locations, destination selection for inbound/download
  categorization, location-aware backfill/device merge, admin root/conflict overview,
  and USB mirror `-Overlay all|local|cloud` (default merged) with `-CloudSource`.
  USB mirror workflow: one analysis pass, mirror including deletions by default
  (`-NoDelete` opt-out), `no_usb` opt-out entries and `-IncludeNoUsb`, `-UsbOnly` cleans
  stale unselected entries, and `-Overlay all` handles loose files/folders. Interactive
  `usb-mirror-tool*.cmd` launchers sync to `_tools/`, scan Local/Cloud/target with
  entry/file progress and current-entry path, show copy/delete totals and paged entry
  lists, apply deletes before copies after one confirmation using a data-only
  FileStream copy engine (no robocopy attributes) with exFAT-normalized timestamps
  and target-attribute/lock retry handling, handle macOS control-character metadata
  names safely, and remove obsolete old launchers.
  Status audit follow-ups: build time is shown in the configured timezone, Show hidden
  lists only hidden jobs with hide/show controls beside Latest downloads, loose USB
  files preserve normalized timestamps, download and inbound forms share classification
  UI and preserve invalid input, and search/archive navigation keeps URLs and return
  anchors. Admin exposes status, rescan, backfill and device-spelling merge;
  `devices.yaml` is no longer read, and list edits keep context with immediate request
  feedback; repository metadata carries the moonweb icon.
  Nightly SQLite backups: `app/backup.py` snapshots `CONFIG_DIR/archive.db` at `00:30`
  local time into `BACKUP_DIR` with the SQLite online backup API, temp-file integrity
  check and atomic rename, day-based rotation (newest file per local day, `BACKUP_KEEP`
  days, `0` = unlimited days with one file per day), an asyncio lifespan scheduler with
  local-date catch-up and shared lock, Admin backup status and **Backup now** (concurrent
  runs rejected), overlap validation for `BACKUP_DIR`, entrypoint preparation of
  `/backup`, no extra dependency, `/backup` volume and backup/restore documentation.
  Cloud metadata support: `_logos` is read from the cloud root first with local fallback;
  startup synchronizes managed `_tools` into local and cloud roots; the USB mirror
  includes root `_logos` and `_tools` with cloud precedence while `_inbound` stays
  local-only and `-UsbOnly` leaves loose files untouched.
  Archive filter scope and search comfort: the Location/USB filter bar sits above the
  group overview and drives group/platform counts, family totals and summary; both
  `/archive` and `/search` add maintenance quick filters, removable active-filter chips,
  highlighted query terms, visible result ranges and the `/` search shortcut.
  Download and entry workflow polish: job cards show worker queue position, speed/ETA,
  expandable per-URL state, direct **Download again** for done duplicates, and entry pages
  gain copy buttons, previous/next links, guide version counts and formatted dates;
  compact USB/location status buttons always confirm location moves.
  Card location switch and large-entry filter: archive and search cards move entries
  between Local and Cloud with inline confirmation and HTMX refresh, and an `over_15gb`
  quick filter finds entries larger than 15 GiB in both views.
- **Next:** No feature is currently scheduled. Remaining work is tracked in Open;
  Phase 4 continues through the manual workflow.

## Phases

- **Phase 0, skeleton (done):** mirrored the layout of `yt-playlist-sync` (Dockerfile with `tini` and `gosu`, `docker-entrypoint.sh`, `docker-compose.example.yml`, `.env.example`, `pyproject.toml` with ruff, `requirements*.txt`, `renovate.json`, `start-dev.sh`, `.moonweb.yml`, `.github/workflows/test.yml` and `build.yml`, `tests/`). Flat `app/` package with `main.py`, `config.py`, `paths.py`, `db.py`, `models.py`, `api.py`, `healthchecks.py`. `/healthz` endpoint. Port 8049.
- **Phase 0b, minimal UI (done):** Jinja2 base template and landing page on `/`, static files mounted under `/static`, mobile-first CSS, no build step.
- **Phase 1, download MVP (done):** `aria2.py` (RPC client), `jobqueue.py`, `runner.py`, `inbox.py` (`POST /api/inbox`), iPhone Shortcut docs and status list in the UI; cancellation, retry, dismissal and reversible hide/show are also implemented. The optional mail poller remains an unwired stub.
- **Phase 2, categorize and search (done):** inbound view, `sidecar.py` (read/write `meta.yaml`), `scanner.py`, `search.py` (FTS5), archive and entry browsing, guides, Admin maintenance and Local/Cloud locations.
- **Phase 3, USB mirror (done):** Windows PowerShell tool with managed `.cmd` launchers under `scripts/`, synchronized to local and cloud `_tools\`; one analysis pass, default mirror-with-delete (`-NoDelete` opt-out), `-Overlay all|local|cloud`, `-CloudSource`, `no_usb` opt-out and `-IncludeNoUsb`, interactive review tool with entry/file progress, and a data-only copy engine with exFAT timestamp normalization and attribute/lock retries.
- **Phase 4, migration (manual, nearly complete):** Existing collections are copied manually from the PCs into `_inbound/` and categorized through the web UI; the migration is reported nearly complete. `app/importer.py` is only a stub: there is no `migration-plan.csv` importer, no dry-run, and no automated move script. The importer is likely no longer needed and remains unscheduled as long as the manual workflow suffices.
- **Delivered after the phases (done):** job cancellation, retry, dismissal and reversible hide/show; Local/Cloud archive locations with atomic entry moves; USB mirror overlay modes, default-with-delete, `no_usb` opt-out, mode launchers and interactive review tool; `86_3D_Print` with `kind: model`; Admin device-spelling merge; nightly SQLite database backups with rotation and catch-up scheduler.

## Rules for the agent

1. Small, separate commits with a prefix (`feat:`, `fix:`, `docs:`, `test:`).
2. One change at a time. Run `ruff check .` and `pytest -q` before the next step.
3. Public repository: no real hostnames, IPs, tokens, personal paths or share names. `.env` is in `.gitignore`.
4. Product code never deletes or overwrites user files (exception: backup rotation may delete only its own old regular `archive-????????-??????.db` files in `BACKUP_DIR`). Moves never overwrite.
5. Tests use a fake aria2 and temporary directories, no network.
6. Linux examples use `vim`, never `nano`.
7. Code, comments, docs and UI texts are English.

## Decision log

- **Filesystem is the truth, DB is an index.** Reason: no second source of truth. The index can be dropped and rebuilt from `meta.yaml`.
- **One entry per folder, `meta.yaml` per folder.** Reason: the archive contains folders with thousands of files; file level comes later.
- **No extraction.** Reason: archives are large (some hundreds of GB); extraction would multiply the storage need.
- **Numeric top-level prefixes with gaps.** Reason: stable sort order on NAS and USB disk, room to insert new groups.
- **aria2 instead of a custom downloader.** Reason: HTTP and FTP are covered; torrents are rare.
- **iPhone Shortcut as share target.** Reason: iOS Safari does not support PWA share targets. Mail ingest is an optional fallback.
- **SQLite on a local volume, not NFS.** Reason: locking problems over NFS; the index is disposable anyway.
- **exFAT USB disk, manual one-shot mirror.** Reason: the disk is used from a Windows PC for flashing large images.
- **Jinja2 + HTMX instead of an SPA.** Reason: no build step, same simplicity as the reference project.
- **Plain `sqlite3` instead of SQLAlchemy + Alembic.** Reason: the index is small and disposable; no ORM or migration tooling needed. Schema version is tracked in `schema_meta` and the index is rebuilt by the scanner.
- **Scanner ignores `_*` and `@eaDir`.** Reason: `_inbound` and `_workbench` are working folders, `@eaDir` is Synology metadata.
- **Migration last.** Reason: the app structure and core workflows (download, categorize, search) come first; copying the old collections and `importer.py` follow afterwards.
- **Inbox API has no token or login.** Reason: access goes through the reverse proxy (nginx/Authelia) or LAN/VPN; the app stays simple.
- **Downloads land directly in `_inbound/`.** Reason: matches the inbound workflow; aria2 runs with `allow-overwrite=false` and `auto-file-renaming=true`, so files are never overwritten. Lone files are wrapped when categorized.
- **HTMX is vendored locally (2.0.11, 0BSD).** Reason: no CDN or network dependency for the LAN UI; status polling uses `/partials/jobs` every 5 s without `location.reload`.
- **aria2 sidecar in the compose example.** Reason: shares the `/archive` volume with the app and authenticates RPC with `ARIA2_SECRET`; the actual deployment uses the same mount layout.
- **Job results are stored as relative file paths (schema v3).** Reason: Phase 2 needs the source URL for meta.yaml.
- **Duplicate check ignores finished jobs when force=true.** Reason: files may be deleted or moved later.
- **Archive index schema v4 is disposable.** Reason: `entries` and `entries_fts` are rebuilt from `meta.yaml` on startup and refreshed incrementally after categorization; the filesystem remains the single source of truth.
- **Sidecar uses PyYAML and atomic writes.** Reason: safe parsing/dumping preserves unknown keys, and a temp file plus replace avoids truncated `meta.yaml` files.
- **Inbound categorization writes metadata defaults and keeps source linkage.** Reason: matched finished jobs supply URL/title/note, single files are wrapped by stem, `packaging` includes `file` for other single files, and conflicts roll back without touching existing targets.
- **Inbound and search UI uses HTMX fragments only.** Reason: no extra JSON endpoints are needed in Phase 2; `python-multipart` is added for HTML form submission, and all updates stay in place without `location.reload`.
- **Active aria2 downloads are protected.** Reason: `.aria2` files are ignored and the files reported by running aria2 jobs are hidden from `/inbound` and rejected for categorization.
- **Archive overview groups indexed entries by top-level group and platform.** Reason: existing `meta.yaml` entries are browsable without a search query; counts and accumulated size come from the disposable index.
- **Rescan runs `scanner.rebuild_index` in a background task.** Reason: large archives take time to scan; the `/archive` panel polls `/partials/archive` with HTMX, shows the indexed count, and needs no JSON endpoint.
- **Metadata gets its own top-level group `07_Metadata` and kind `metadata`.** Reason: databases, dumps and metadata about games are neither games, tools nor emulators; the numeric gap between 04 and 11 was reserved for this.
- **Index rebuild preserves the existing index when `ARCHIVE_ROOT` is missing or unreadable.** Reason: a temporarily unavailable mount or scan failure must not empty a good catalog; rescan reports `archive root not available, index kept`.
- **USB mirror is a PowerShell/robocopy script running directly on Windows.** Reason: the exFAT disk is handled from a Windows PC; no WSL, Bash or rsync dependency. Default is a `/L` dry-run with an Apply? prompt, write checks verify drive, marker and populated source, `-Delete` requires `/MIR` with preview and second confirmation, and the marker is protected with `/XF`.
- **`-UsbOnly` uses a simple top-level text match for `usb: true`.** Reason: no YAML module or additional dependency is needed on stock Windows PowerShell; no matching entries changes or deletes nothing.
- **Meta editing only changes editable metadata fields and refreshes the index.** Reason: platform/group folder paths remain the filesystem taxonomy, unknown keys/source/schema/size stay untouched, invalid input leaves `meta.yaml` unchanged, and a valid save updates SQLite/FTS5 immediately.
- **Categorization reuses existing platform spelling case-insensitively.** Reason: prevents case-only duplicate level-2 folders without renaming existing archive folders; canonical renames remain a migration task.
- **USB mirror excludes are explicit root-only paths and the source scan runs once.** Reason: nested content folders such as `_extras` and OS directories at the USB drive root must be handled separately, and repeated NAS scans per job are avoided. Mirrors to the source drive or overlapping paths are refused to prevent destructive `/MIR` runs.
- **`@eaDir` is excluded as a bare name everywhere; underscore dirs and `#recycle` stay root-only.** Reason: Synology creates `@eaDir` in every folder, while `_inbound`/`_tools` and `#recycle` only matter at the archive root.
- **USB mirror writes into `<DriveRoot>\<TargetFolder>` while the marker stays in the drive root.** Reason: keeps the USB root clean and limits `/MIR`/`-Delete` to the target folder; `-TargetFolder` is validated as a simple name including reserved Windows device names, and the folder is created only during a real run.
- **Omitting `-Drive` lists only local fixed/removable drives and preselects a unique marker drive.** Reason: network, system and source drives must not be offered for destructive mirror runs; marker presence makes the right USB drive recognizable without hardcoded letters. The `.cmd` starter pauses at the end so messages such as `No eligible local drives` remain readable.
- **The app provisions `_tools` from the container image on startup instead of a CI/CD copy to the share.** Reason: the container already has `ARCHIVE_ROOT` mounted, so no share credentials or host paths belong in CI; the bundled script version matches the deployed image. Only the two managed script files are written and overwritten on updates, other `_tools` files remain untouched, and sync failures are logged without blocking app startup.
- **Web downloads may pre-select one category, applied by the worker after `done` (schema v5).** Reason: known destinations avoid the extra `/inbound` step while preserving the manual flow for unknown items; all-or-nothing validation and the explicit form submission keep metadata writes intentional. Exactly one downloaded result is handled; conflicts or unexpected results leave the file in `_inbound/` with a visible job error, and pending work retries after restart.
- **Downloads request `file-allocation=none` from aria2.** Reason: archive roots frequently live on NFS, SMB or share/FUSE mounts where `fallocate` is unavailable and aria2's default `prealloc` fails with error 17; disabling file preallocation works everywhere while keeping `allow-overwrite=false` and `auto-file-renaming=true` intact.
- **`_inbound/` is ensured on demand instead of only at startup.** Reason: the app never deletes the directory, but an external cleanup or mount change should not leave downloads and `/inbound` broken until restart; best-effort recreation logs failures without turning listing or queueing into errors.
- **Failed and cancelled jobs can be dismissed; done jobs are not dismissible.** Reason: failed/cancelled rows are noise on the landing page and carry no source metadata, while done rows supply source linkage for inbound categorization and duplicate checks. Dismiss only deletes the job row in SQLite, never files, and refuses other statuses.
- **Editing `platform` moves the entry folder into the new platform folder.** Reason: the filesystem taxonomy is the source of truth, so a metadata-only platform change would leave path and index inconsistent. The move is conflict-safe and rolled back if the sidecar write fails; case-insensitive spelling reuse avoids duplicate level-2 folders without renaming existing folders.
- **USB mirror drive listing filters local disks in WMI and probes the marker before volume details.** Reason: an unfiltered `Win32_LogicalDisk` query touches mapped network drives and slows down or blocks the first prompt; a server-side `DriveType` 2/3 filter avoids network reads, and a unique marker drive can be used after querying only its details. A missing marker still refuses by default and is created only after an explicit `y` prompt following the source, drive and target checks; `CreateNew` never overwrites an existing path.
- **Inbound listing hides only aria2/system names, while target entry names are sanitized.** Reason: downloads and imports may legitimately start with `_` or `.`, so hiding every hidden-prefix name loses user items; the scanner still skips hidden-prefix archive folders, so categorization strips leading `_`, `.` and spaces from the target entry name and rejects an empty result.
- **The web download form exposes `force` as a Download again checkbox.** Reason: re-downloading a finished URL should not require the API; the form passes the flag to the same queue duplicate rules, so only `done` jobs are re-queued and active jobs remain conflicts.
- **The build workflow logs only the webhook summary fields.** Reason: the response body may contain deployment details and must not leak into logs; HTTP status, `updated` and `failed` are enough to decide success. `updated=0` is a warning because no matching container needed an update, while non-200 or `failed > 0` remains a real failure.
- **Device images derive missing `target_device` from a configurable `devices.yaml`.** Reason: the device is not always the level-2 folder (for example `Amiga/theA1200-fw-upgrade-v1.0.5` → `The A1200`), and new devices should not require a code deploy. Directory exact matches are checked before entry name/title/URL containment, longest aliases win, and existing non-empty metadata always takes precedence.
- **Device backfill is an explicit `/archive` preview/apply action, never automatic.** Reason: `meta.yaml` is only written on explicit user action; the preview scans filesystem metadata without writing, apply re-reads each entry under the entry lock, updates only still-missing `device_image` target devices, preserves unknown keys and continues after per-entry failures.
- **Schema v6 indexes `target_device` in FTS5 and copies existing FTS rows during migration.** Reason: device filtering and search are required, and copying preserves a working index during upgrade even when `ARCHIVE_ROOT` is temporarily unavailable; the index remains disposable and rebuildable.
- **Platform and device logos live in `<ARCHIVE_ROOT>/_logos/` and are served read-only.** Reason: the archive is the filesystem source of truth and artwork must not bloat the repository or container image; keeping logos under a `_` folder leaves the scanner and metadata untouched. Normalized matching plus `devices.yaml` aliases avoids renaming files for display spelling, and serving only catalog-resolved files with restrictive headers prevents traversal and script execution.
- **Getting started guides are plain-text files inside the entry folder with URL metadata.** Reason: the guide belongs to the entry and must travel with archive backups and USB mirrors, while storing it as a separate file keeps `meta.yaml` small and avoids rendering fetched HTML. Every save creates the next free `GETTING_STARTED-N.txt` so existing or hand-edited files are never overwritten; old versions remain until the user removes them. Fetching uses only public HTTP(S), rejects non-public resolved addresses and redirects, caps size/time, prefers `<article>`/`<main>` extraction, and falls back to an editable preview or manual paste because JavaScript pages and unusual layouts cannot always be extracted reliably.
- **Explicit `target_device` can be supplied with a categorized download.** Reason: the platform folder and target device can differ (for example platform `Amiga`, device `Pi400`), and automatic derivation from path/title/URL is only a fallback. The field follows the existing all-or-nothing classification rule, is stored on the job (schema v8), canonicalized via `devices.yaml` during categorization, and wins over derivation without changing manual inbound overrides.
- **Optional `guide_url` on downloads follows the job through categorization with best-effort fetch.** Reason: users often know the guide while queuing the download, so the URL is stored on the job (schema v7) and copied into `getting_started` during automatic or manual categorization. Fetching after the move is non-fatal and retryable from the entry page, keeping downloads and categorization independent from external website availability. `entries.has_guide` only powers UI badges; the text stays on the filesystem and is not in FTS5.
- **The `8x` taxonomy range is software and never games.** Reason: `81_Misc_Emulators` covers emulators, `82_System_Software` covers OS, firmware, AI and general utility software, and `83_Tools_PC_Games` covers mods, mod tools, trainers, cheat tables and utilities for modern Windows 10+ PC games. Tools and miscellaneous software belong there rather than in game groups.
- **Topic-specific non-emulator software gets 5x groups `51_BBS`, `52_Sound` and `53_Graphics`.** Reason: BBS, audio and graphics tools are not emulators and should not be categorized with a topic name as the platform; the actual platform (`Windows`) and software entry live below the topic group, while `81_Misc_Emulators` stays focused on emulators and emulator-related tools.
- **`83_Tools_PC_Games` means modern Windows 10+ PC-game software, not retro `DOS_WIN`.** Reason: DOS, Windows 95 and Windows 98 games/mods must remain in the retro taxonomy (`02_Games/DOS_WIN` or `01_Collections`); 83 entries are placed directly under the group without a level-2 platform folder.
- **PC game mods get their own top-level group `85_PC_Mods`.** Reason: actual mods and mod collections (for example Assetto Corsa mods, Minecraft worlds/add-ons, Star Wars mods) are content rather than tools; keeping them separate from `83_Tools_PC_Games` makes the taxonomy clearer, with entries directly under the group and `platform: Windows`.
- **Curated media gets its own top-level group `91_media` with kinds `music` and `video`.** Reason: selected music and video belong in the searchable archive while remaining separate from retro collections, games, tools and emulators; `Music` / `Video` as level-2 folders keeps the existing `<group>/<platform>/<entry>` layout and needs no schema change.
- **Personal PC savegames get their own top-level group `84_PC_Savegames` and kind `savegame`.** Reason: savegames are neither games, tools, software nor media; separate entries under `84_PC_Savegames/Windows/<entry>` make them searchable and leave one representation per save entry without mixing them into game collections.
- **Group overview cards link to a `<group>/`-prefix archive filter instead of fragile page anchors.** Reason: with more entries than one page, groups beyond the current page were not reachable from the overview; a query parameter stays bookmarkable, keeps pagination total and empty states correct, and is preserved by Rescan, polling and backfill requests. The links add an `#archive-entries` fragment so the filtered entries section is scrolled into view after navigation.
- **Entry contents are listed read-only on demand and never indexed per file.** Reason: users need to see and play files inside an entry without weakening the folder-level index or rebuildability. Direct folder listings with breadcrumbs and bounded pagination keep huge entries usable, while skipping ignored names, symlinks, special files and app `meta.yaml` avoids unsafe or noisy output.
- **Inline media uses an extension allowlist and the existing archive tree only.** Reason: serving arbitrary archive files inline on the authenticated web origin could expose HTML/SVG active content. Allowlisted audio/video MIME types with regular non-symlink file checks, `Content-Disposition: inline`, `nosniff`, Range/HEAD support and a download fallback make playback practical without introducing a transcoder or per-file database; browser codec limits such as MKV remain documented.
- **Canonical platform names are `DOS_WIN`, `Windows`, `Atari ST` and `GameCube_Wii` (corrected from `Windows 11`).** Reason: `DOS_WIN` covers retro DOS and Windows through Windows 98 and never modern Windows; `Windows` stays the established label for modern Windows 10/11-era content, so no folder or metadata rename is needed; `Atari ST` keeps its established spelling with the space; `GameCube_Wii` reflects one emulator covering both consoles and avoids introducing a separate multiplatform label.
- **Multi-URL jobs download sequentially into one title folder and store per-URL state in `jobs.items` (schema v9).** Reason: one entry can contain many files without creating one job per file; the safe title is both staging folder and entry name, sequential downloads keep progress predictable and reuse the single worker, and per-URL GIDs/status/files allow recovery and precise duplicate checks. Active staging folders are hidden as a whole, and any failed URL keeps completed files for manual handling instead of partially categorizing the entry.
- **Single-URL magnet downloads reuse the existing aria2 sidecar instead of a second torrent container.** Reason: aria2 already supports BitTorrent and shares `/archive`; per-request `seed-time=0` and `bt-save-metadata=false` prevent seeding after completion and stray `.torrent` files, while no BitTorrent ports are published. Magnets stay single-URL jobs so the torrent's own top-level folder becomes the entry folder; the magnet remains as `source.url` provenance.
- **Direct `.torrent` URLs are single-URL torrent jobs followed in memory.** Reason: users may have a `.torrent` link instead of a magnet; `follow-torrent=mem` makes aria2 parse the fetched torrent without leaving a `.torrent` file in `_inbound/`, and `seed-time=0` keeps the same no-seeding guarantee. Restricting to single URLs avoids nested torrent folders inside multi-file staging.
- **Don't fail jobs on short aria2 RPC stalls and never leave orphan downloads behind.** Reason: BitTorrent metadata and `tellStatus` with tens of thousands of files can block aria2 beyond 10 seconds; a 10-second timeout marked jobs failed while aria2 kept downloading, so the worker started further torrents in parallel. A 120-second timeout, lean progress queries without file lists, fetching files only on completion, and `forceRemove` plus a worker pause on transport errors keep at most one untracked download from surviving and preserve strict sequential processing.
- **Follow `followedBy` GIDs for torrent metadata downloads.** Reason: aria2 completes the magnet/`.torrent` parent GID after metadata and downloads the actual files under a child GID. Treating the parent as done marked jobs complete at a few megabytes while the child kept downloading untracked; persisting the single followed GID in item state keeps progress, recovery, cleanup and active-inbound protection attached to the real download. Multiple followed GIDs are rejected rather than guessing.
- **Reconcile aria2 against tracked jobs on worker startup.** Reason: aria2's session restores downloads after a container restart, including downloads from failed or completed jobs. Removing active/waiting GIDs that belong to no queued/running job (while keeping tracked `followedBy` children) prevents untracked resume and parallel torrent downloads without manual session-file cleanup.
- **Retro books and documentation get their own top-level group `54_Documentation` with kinds `book` and `documentation`.** Reason: manuals, books and documentation are neither software, games, metadata nor media; extending the 5x topic groups keeps the `<group>/<platform>/<entry>` layout with the subject platform (or `General` for cross-platform works), while the existing `magazine` kind covers retro magazines and general non-retro works stay out of scope. No schema change is needed.
- **`91_media` contains only retro-game videos and retro-game music; inline playback stays read-only.** Reason: the media group is for game-related videos (for example intros and trailers) and game soundtracks; films, series, concerts and other non-retro media do not belong in the archive. The contents browser lists files and serves allowlisted audio/video formats inline for playback without writes, uploads, edits or transcoding.
- **Photos of retro fairs and community meetups get their own top-level group `92_Event_Photos` with kind `photos`.** Reason: event photos are neither games, software, documentation nor game media and do not fit the video/music-only `91_media`; `Fairs` / `Meetups` as level-2 folders keep the existing `<group>/<platform>/<entry>` layout with event-plus-year entries, while private retro photo collections and general non-event photos stay out of scope. No schema change is needed.
- **Align Downloads and Latest downloads headings on one two-column row.** Reason: the job list previously started as an unheaded side panel below the full-width Downloads heading, so it looked visually detached from the form. Both headings now live inside their grid columns with matching typography, the left form and right cards begin aligned beneath them, and mobile stacks them in reading order.
- **Redesign the download form and share classification behavior with inbound.** Reason: the landing form mixed a 3-column field grid, unstyled textarea, full-width checkbox input and a raw 4-column taxonomy grid, producing an uneven layout. It now has explicit URL/details/download-again/categorization/action sections, readable grouped group and kind labels, proper textarea/checkbox/focus styling, and the same `classification.js` used by inbound for device-installation coupling and target-device hints.
- **Bake build metadata into the image and expose it in the UI.** Reason: successful CI builds and Watchtower updates were hard to verify from the app itself, and stale HTML/CSS made deployments look missing. CI now passes the Git SHA and UTC build timestamp as image build args, the footer and Admin Build row show them, static asset URLs carry the short SHA as a cache-busting query, and HTML responses use `Cache-Control: no-cache`; local builds remain `dev`.
- **Inbound categorization preserves failed input and guides valid choices.** Reason: validation and conflict errors previously reset every field on every item, forcing re-entry. The failed item now retains platform/kind/group/target-device and gets an error border, readable grouped group options and kind labels use explicit placeholders to avoid accidental defaults, and progressive JavaScript couples `device_installation` with `12_Device_Installations` and marks target device required while the server remains authoritative.
- **Keep archive anchors in `return_to` back links.** Reason: query and page offset alone returned to the filtered archive at the top of the page. Archive context now appends `#platform-<hash>` for a highlighted platform or `#archive-entries` otherwise, matching the entry-list heading ids and page offsets so **Back to results** scrolls to the selected section.
- **Add job retry and redesign edit metadata.** Reason: failed/cancelled downloads had to be re-entered manually, while categorization failures only left a dead-end card; Retry re-queues the original job settings safely and failed categorization links to Inbound. The edit form now uses card fieldsets, readable kind/packaging labels and a required target-device marker for device installations, while keeping return context and save behavior unchanged.
- **Merge device spelling variants from Admin and carry `return_to` through Edit metadata.** Reason: without `devices.yaml`, case/punctuation variants can appear as separate devices, so Admin detects normalized duplicates and offers an explicit confirmed merge that scans filesystem metadata under the entry lock, preserves unknown keys, refreshes the index, moves device-installation folders conflict-safely, reports per-entry failures and never deletes files. Entry edit links now carry validated local `return_to` through hidden form state and Cancel/save redirects, landing on the updated entry page with **Back to results** intact.
- **Optimize `/inbound` loading.** Reason: active-download checks could block sequentially up to aria2's 120-second timeout, folder sizes were recursively walked on every request in the event loop, and each item scanned all done jobs and files. GID checks now run concurrently with limited fields and a 2-second timeout, scans run in a worker thread, folder sizes use a 30-second bounded cache invalidated by directory signature, and done-job sources are indexed once by top-level inbound name.
- **Add job cancellation, entry links, relative job ages and a sticky colored header.** Reason: finished categorized jobs did not lead back to their entry, raw ISO timestamps were hard to read, and active downloads could not be stopped from the UI. Cancelling is cooperative and file-safe (queued DB transition; running `forceRemove` plus worker cancel flag, confirmation for running jobs, no file deletion, `404`/`409`/`502` errors), while the sticky warm surface keeps navigation visible and root scroll padding prevents anchors from hiding underneath.
- **Preserve search and navigation context in URLs and back links.** Reason: live HTMX search previously left the browser URL stale, entry pages always returned to the unfiltered archive, and the main navigation had no current-page state. The search form now hits `/search` with URL replacement (the route returns the partial for HTMX), pagination pushes URLs and offers **Clear filters**, entry links carry an allowlisted local `return_to` through contents/guide navigation with `/archive` as fallback, and navigation uses `aria-current="page"`.
- **Remove the optional `devices.yaml` catalog and derive device vocabulary only from indexed entries.** Reason: target devices are explicit entry metadata like platforms; a separate config duplicated values and created confusing alias/derivation rules. The known device list is now the distinct indexed `target_device` values, inputs canonicalize against them with case/punctuation-insensitive matching, first spelling of a new device wins, no automatic derivation runs, and Admin/backfill/forms use only these maintained archive values. Existing `devices.yaml` files are ignored and never deleted.
- **Archive platform selections jump to a stable platform anchor on the correct page.** Reason: highlighting alone still left the user at the top of the entries section. A deterministic `platform-<hash>` id shared by the overview link and entry-list heading provides a stable target, and cumulative per-group platform offsets let links to platforms after the first 50 entries open the page containing that heading before scrolling.
- **Archive platform rows select and highlight a platform within the group instead of filtering entries.** Reason: users want the whole group's entries to remain visible; selecting a platform should only mark that platform row and its heading in the entry list, with an optional highlight kept through pagination and cleared without losing the group filter. This supersedes the short-lived combined platform-filter behavior from v0.59.
- **Archive platform rows filter by platform in combination with the group filter.** Reason: each row represents one exact platform, while the old link silently showed every platform of the group. Group names now link to the whole group, platform rows carry both `group` and `platform` (with explicit empty `platform=` for unassigned entries), and the filter state, active markers, empty messages and pagination preserve both parameters.
- **Landing-page cards are whole-card links, with Status last pointing to `/admin`.** Reason: the summary cards are navigation shortcuts, so the full card should be clickable rather than tiny inline links; Status is a maintenance entry point and belongs with Admin after the three archive-workflow destinations.
- **Admin separates optional `devices.yaml` configuration from archive target devices and falls back to indexed names.** Reason: `target_device` values in `meta.yaml` are the actual devices in use, while `devices.yaml` only supplies canonical names and aliases for automatic derivation; a missing config must not make the archive look device-less. The Devices panel lists both sources with counts, labels the config as optional, and backfill uses indexed target-device names as canonical fallback devices when no configured devices exist.
- **Operational status, index rescans and device configuration overview live on `/admin`.** Reason: rescanning, metadata-parse diagnostics, system health and `devices.yaml` configuration are maintenance tasks rather than catalog browsing. Moving Rescan from `/archive` keeps the archive page focused, records scan issues and last-scan state in memory, exposes aria2 health with a short RPC timeout, and shows missing/invalid device configuration without breaking the rest of the page.
- **Device backfill lives under `/admin` and writes only explicit per-entry assignments.** Reason: a read-only preview plus all-or-nothing derived apply left unmatched images unassignable. An editable row per missing `device_image` entry (suggested values prefilled, unmatched blank, device datalist) lets users override or manually assign devices, while blank fields are skipped and each submitted path/device pair is revalidated under the entry lock before writing only `target_device`.
- **The archive UI groups top-level groups into digit-range families with built-in icons.** Reason: the flat group/platform grid mixed unrelated groups and hid transitions between `0x`, `1x` and `5x`; nesting range families, one block per top-level group and platform rows inside each block makes the taxonomy scannable while keeping the same filters, counts and links. Built-in inline SVG icons avoid new archive assets and image routes, and unknown groups fall back to a numbered tile.
- **Large directories are browsed via disposable async listing cache, not per-file indexing.** Reason: MAME has ~42,000 files in one folder; stat-ing all children on every request over NFS exceeded timeouts and blocked the event loop. Scanning names/types only, stat-ing just the visible page, caching the scan by directory signature, and running slow scans in a thread with a short wait/pending message keeps the filesystem as the source of truth, preserves rebuildability, and keeps other app requests responsive without schema or persistent cache files.
- **Finished download jobs are reversibly hidden instead of deleted, and active progress shows per-URL context.** Reason: `done` rows are still needed for duplicate detection and Inbound source linkage, so cleanup only sets `jobs.hidden_at` (schema v10) while files and duplicate semantics stay untouched. `Hide finished` skips jobs whose categorization is still pending, Show hidden/Restore makes hiding reversible, and exposing per-URL `items` in the UI shows the active URL and done count for multi-URL jobs alongside a native progress bar.
- **USB mirror uses opt-out `no_usb` instead of opt-in `usb`.** Reason: almost all archive entries go to USB, so excluding the rare exceptions is less work than marking every included entry. Legacy `usb` keys are ignored and preserved, schema v12 adds `entries.no_usb`, default mirror runs skip `no_usb: true` (and treat stale excluded entries as removable in mirror mode), `-IncludeNoUsb` overrides the exclusion, and UI toggles/filters use Included/Excluded semantics.
- **USB mirror marking is a dedicated explicit toggle and a three-state filter.** Reason: `usb` is an exception flag for the manual USB mirror, so users need one-click Add/Remove without opening the full metadata form, and reviewing the selection needs All / Marked / Not marked in both search and archive. `set_entry_usb()` writes only that flag under the entry lock, preserves unknown keys and refreshes the index; list toggles re-render the current partial so filters and pagination stay in place, while archive group overview counts remain global.
- **Entry contents filter and sort in memory on the cached scan; downloads serve any safe file as attachment.** Reason: large folders need quick name lookup and ordering without stat-ing thousands of files over NFS, so filtering/sorting never triggers a rescan and only the visible page is stat-ed. Media keeps its allowlisted inline playback via `/archive/file`, while every other regular non-hidden file can be retrieved via `/archive/download` with attachment disposition instead of exposing it inline.
- **Local and Cloud archive roots are merged in the app; entry moves between them are atomic renames.** Reason: users want to choose which entries live in the synced cloud folder (for example Dropbox) and which stay local without splitting the catalog. Both roots share the same filesystem, so `os.rename` moves an entry folder atomically without copying or deleting data. The index distinguishes `(location, path)` and marks identical paths in both roots as conflicts instead of silently picking one; inbound/tools/logos stay local for now.
- **USB mirror copies data and timestamps but not source attributes (`/COPY:DT`).** Reason: SMB sources can expose sparse, offline or compressed flags that exFAT cannot represent, so robocopy failed with error 87 while changing attributes even though the file data had been copied. Timestamps still help incremental runs; archive files do not depend on Windows attributes on the USB disk.
- **Complete device installations get their own group `12_Device_Installations` and kind `device_installation`.** Reason: emulator/tool installations with their game or data files (for example a macOS FS-UAE or MAME setup) are more than a device image but not a standalone game collection, so they belong under `<group>/<target_device>/<entry>` with an explicit required `target_device` and the emulated `platform` in metadata. Keeping the target device as level-2 folder makes installations easy to find without mixing them into `11_Device_Images`; category validation requires kind/group pairing and a safe target-device folder, platform edits stay in place while target-device changes relocate the entry.

- **USB mirror uses one analysis pass and applies mirror-with-delete by default without interactive prompts.** Reason: the former workflow ran two separate robocopy `/L` previews and asked two `y/N` questions per sync, repeating long scans. One analysis pass (`/MIR /L` in default mirror mode or `/E /L` with `-NoDelete`) builds copy/update, stale-entry and loose-file tasks; without `-Apply` it only prints the plan, with `-Apply` it executes once without further prompts. `-UsbOnly` mirror mode removes stale target entries outside the current `usb: true` selection and aborts on empty selection; `-Overlay all` also mirrors loose files/folders outside entries and removes stale loose target items. This supersedes the earlier dry-run-with-Apply-prompt decision.
- **USB mirror mode `.cmd` launchers are container-managed and synchronized with the script.** Reason: double-click workflows should not require remembering flags; each launcher fixes overlay/delete/analysis behavior while still passing extra arguments such as `-Drive`, and `usb-mirror.cmd` remains the generic custom-mode starter. They are bundled and updated together with `usb-mirror.ps1`.
- **USB mirror uses an interactive review tool with file-level analysis and entry-list drill-down.** Reason: with limited USB free space and hundreds of entries, a plain robocopy preview made it hard to see copy/delete volume and which entries were affected. The tool scans Local, Cloud and target once with entry/file progress, combines roots, respects `no_usb`/`-IncludeNoUsb`, reports Copy Local, Copy Cloud, Delete and free-space projections, offers paged entry lists, and applies only after one confirmation by deleting first (freeing space) then copying changed entries and loose files without reanalysis. `usb-mirror-tool*.cmd` launchers replace the older `.cmd` files and set overlay/usb-only presets; obsolete launchers are removed on `_tools/` sync.
- **USB mirror analysis uses directory-enumeration metadata and file-level progress.** Reason: PowerShell `GetFiles` plus per-file `FileInfo` caused extra SMB metadata calls for huge entries, and progress only per entry looked like a hang while scanning a large collection. `DirectoryInfo.EnumerateFiles`/`EnumerateDirectories` reuse enumeration metadata, progress updates at least every 250 files inside an entry with the current entry path, and periodic `Write-Host` milestones are replaced by live `Write-Progress` plus phase start/end lines so console output stays ordered.
- **Retro-hardware 3D-print projects get their own top-level group `86_3D_Print` and kind `model`.** Reason: STL/SCAD/STEP models with documentation and photos are neither software, games, documentation nor media, so they need a dedicated non-game 8x category. Entries live directly under the group with `platform` as metadata (for example `MiSTer`) and no platform folder; the shared direct-group layout also keeps `83_Tools_PC_Games` and `85_PC_Mods` categorization consistent with their documented layout.

- **USB mirror directory scans build relative paths from enumeration data, not `Path.GetFullPath` on child names.** Reason: macOS custom-icon marker files named `Icon` plus carriage return (inside `.boxer` bundles) made `Path.GetFullPath` throw and aborted the whole directory scan, producing false warnings and incomplete target maps. Relative paths are now composed from parent/child names with per-item error counting and sanitized warnings, and deletion uses extended-length `\\?\` fallbacks for such existing target files.
- **USB mirror copies files with a data-only stream instead of robocopy.** Reason: even `/COPY:DT` triggered exFAT error 87 ("Dateiattribute werden geändert") on older SMB files during mirror updates. The tool now builds exact per-file copy operations during analysis, deletes first, then copies only changed files through a data-only `FileStream` helper (no source attributes/ADS/sparse flags), sets destination last-write time best-effort, reports unified copy progress, and counts per-file failures.
- **USB mirror clamps timestamps to exFAT's valid range and compares against the clamped value.** Reason: Amiga entries contain files dated 1978, before exFAT's 1980 minimum, so setting `LastWriteTimeUtc` failed and a source-vs-target timestamp comparison would recopy them every run. Analysis and copy now normalize timestamps into the exFAT range (1980-01-02 to 2107-12-30 UTC), so those files get one stable target timestamp; remaining timestamp failures are counted in a single summary warning.
- **USB mirror clears blocking attributes and retries transient copy locks.** Reason: existing USB target files can carry `ReadOnly`/`Hidden`/`System` attributes (or be briefly held by Explorer/antivirus), causing access-denied errors when `FileMode.Create` truncates them. The data-only copy helper clears those attributes before opening the destination and retries failed copies up to three times with a 250 ms pause; source files stay untouched.
- **List edit actions preserve filter context and requests give immediate feedback.** Reason: editing an entry from a filtered archive/list search previously dropped the return context and search had no edit action at all, while double clicks could queue duplicate actions and pending requests looked frozen. Archive/search edit links now pass the existing validated `return_to`, search cards include **Edit metadata**, HTMX action forms/buttons use `hx-disabled-elt` plus a delayed top progress bar that ignores polling, and a shared `ui.js` disables classic POST submit buttons and resets them on `pageshow`.
- **`devices.yaml` is removed and its earlier entries are historical.** Reason: commit `c8cb750` replaced the configurable device catalog with explicit `target_device` metadata canonicalized against indexed values; `devices.yaml` is ignored and never read, so derivation, aliases and backfill through that file no longer exist.
- **Migration runs manually; the importer is likely no longer needed.** Reason: collections are copied into `_inbound/` and categorized through the UI, and the migration is nearly complete; no `migration-plan.csv` import and no dry-run are planned while the manual workflow suffices. `app/importer.py` remains a stub.
- **Backups are manual.** (Historical; superseded by the nightly SQLite backup decision below.) Reason: the archive is the source of truth, including `meta.yaml`, guides, `_tools` and `_logos`; the SQLite `entries` index is disposable. `CONFIG_DIR/archive.db` only needs backup to keep the jobs table and download history; there is no backup code.
- **Nightly SQLite backups replace the manual database copy while the archive tree stays externally backed up.** Reason: the archive roots live on the NAS and are backed up there, so the in-app job only needs `CONFIG_DIR/archive.db` to preserve jobs and download history. The online backup API handles WAL safely, a temp file plus integrity check and atomic rename avoid partial copies, rotation deletes only exact `archive-*.db` backup files, and a small asyncio lifespan task provides 00:30 scheduling and catch-up without adding APScheduler; failures are logged and never block the service.
- **Backup rotation counts days and Admin exposes backup state and manual runs.** Reason: multiple runs per day should not reduce retention below `BACKUP_KEEP` days, so only the newest file per local day survives and `BACKUP_KEEP=0` means unlimited days with one file per day. The scheduler and `Backup now` share a lock to reject overlapping runs, status is kept in memory with the last success derived from `BACKUP_DIR` at startup, and `BACKUP_DIR` must not overlap archive/cloud/config paths.
- **Cloud keeps `_logos` and `_tools` backed up while local remains the launcher root.** Reason: moving `_logos` into the synced cloud root backs up artwork without bloating the repository, and cloud-first loading with local fallback keeps existing local logos working during migration. Managed `_tools` scripts are synchronized into both roots because the USB mirror launchers rely on their parent folder as the default local source; the USB mirror includes both metadata folders from source and target scans with cloud precedence on duplicate paths, while `_inbound` stays local-only. Moving existing `_logos` and custom `_tools` files between roots remains a manual step.

- **Archive filters apply to the whole page, not only the entries list.** Reason: the Location and USB mirror selects were already present under Entries, but users looking at the group overview missed them and group counts ignored the USB filter. The filter bar now sits above Groups, `archive_groups()` accepts `no_usb`, and group/platform counts, family totals and the archive summary follow both active filters while existing links and pagination keep the filter state.

- **Phase 2 adds maintenance quick filters, removable active-filter chips and search comfort.** Reason: curating a large archive needs direct access to entries missing guides, conflicting across locations, flagged for extraction or lacking target devices without scanning badges manually. Both `/archive` and `/search` use `=1` quick flags (`no_guide`, `conflict`, `needs_extract`, `missing_device`), chips remove individual filters while preserving the rest, archive group counts follow the flags, search results highlight query tokens and show visible ranges, and `/` focuses the search field; quick flags stay synchronized through HTMX URL updates so live search does not drop them.

- **Phase 3 polishes the download and entry workflow.** Reason: multi-URL jobs hid their per-URL state, queued jobs gave no order, running progress lacked speed/ETA, duplicate finished downloads required manually ticking the force checkbox, and entry navigation/copying/dates were awkward. Job cards now expand per-URL lists, show worker queue position and aria2 speed/ETA (kept in item JSON, no schema change), duplicate done jobs render a direct **Download again** form, entry pages add copy buttons, previous/next links in the same group/platform, guide version counts, and formatted dates with raw values kept in `datetime`.

- **Entry actions are compact status buttons and location moves always confirm.** Reason: long action labels cluttered cards and moving between Local and Cloud had no confirmation on the edit page. USB toggles now read `USB ✓` / `USB ✕` with the action in `title`/`aria-label`, and entry/edit pages show a `Local ⇄` / `Cloud ⇄` status switch whose first click reveals an inline `Move to …? [Move] [Cancel]` step; edit moves warn about unsaved changes and redirect back to the edit page at the new location. **Edit metadata** is shortened to **Edit**.

- **Archive and search cards expose the location switch directly, and large entries get a quick filter.** Reason: moving between Local and Cloud should not require opening the entry page, so cards reuse the inline-confirmed `Local ⇄` / `Cloud ⇄` switch with HTMX list refresh (and inline conflict errors). The `over_15gb` quick filter (`size_bytes > 15 GiB`) makes oversized entries easy to find in both views while reusing group counts, chips, pagination and hidden-flag sync.
- **Retro cheats get their own top-level group `55_Cheats`.** Reason: retro cheat sheets and collections are neither documentation collections nor modern PC cheat tables; extending the 5x topic groups keeps the `<group>/<platform>/<entry>` layout with the subject platform (or `General` for cross-platform works), while modern Windows PC cheat tables stay in `83_Tools_PC_Games/Cheat_Tables`. No schema change is needed.
- **Split retro literature and fiction out of `54_Documentation` into `56_Retro_Literature` and `57_Novels`.** Reason: retro non-fiction books and magazines are not platform manuals/documentation, and novels/fiction are not retro documentation; `54_Documentation` keeps platform manuals, hardware/software documentation and technical/reference books, `56_Retro_Literature` holds retro books and magazines by subject platform (or `General`), and `57_Novels` holds novels and other fiction, while general non-retro non-fiction stays out of scope. No schema change is needed.
- **Retro toy collections get their own top-level group `93_Retro_Toys` with direct entries.** Reason: toy photos, packaging scans, videos and inventories are neither retro-game media nor event photos and have no computer platform; extending the 9x range with direct `<group>/<entry>` entries and `platform` as brand/topic metadata keeps them grouped without empty platform folders, and platform edits do not move entries. No schema change is needed.
- **Extend `91_media` with the media type `Pictures` for game screenshots.** Reason: screenshots are not video or music, and a separate top-level group would duplicate media handling; `91_media/Pictures/<entry>` with `kind: photos` and `platform: Pictures` keeps game screenshots together with other game media, while films, series, concerts and other non-game media remain out of scope. No schema change is needed.
- **Standalone handheld and robot device packs get their own top-level group `13_Device_Packs` and entry kind `device_pack`.** Reason: handhelds and robots such as AIBO, Odroid Go, Pocket GO and Ambernic are standalone consumer devices with firmware/SD-card/memory-stick packs, distinct from computer/platform/FPGA/software device images in `11_Device_Images`; `<group>/<platform>/<entry>` keeps device families separate, `device_pack` names the pack entries, and accompanying cards/manuals remain possible as collection/documentation entries. No schema change is needed.
- **Retro tools and source code get the 5x groups `58_Tools` and `59_Sourcecode`.** Reason: tools such as Directory Opus and source code projects such as the Atari ST Amiga Demo 2 source are neither games nor documentation/cheats and need their own topic groups with the target platform as level 2. Entries use `<group>/<platform>/<entry>`, `58_Tools` uses `kind: tool`, `59_Sourcecode` defaults to `kind: other`; other non-emulator software groups remain unchanged and no schema change is needed.
- **Extend `91_media` with the media type `Podcasts` and kind `podcast`.** Reason: curated podcasts and radio features about retro computing, gaming and related nerd/digital culture are neither books, software nor game media, and the existing audio playback already covers MP3 files. A new `Podcasts` media type under `91_media` keeps the existing `<group>/<media type>/<entry>` layout, uses `platform: Podcasts` and `kind: podcast`, and leaves the existing `Music`, `Video` and `Pictures` media types unchanged; films, series, concerts and other non-podcast media stay out of scope.
- **Retro TV series fan collections get their own top-level group `94_Retro_Series` with direct entries.** Reason: curated fan collections such as The Tripods mix fan sites, themes, trailers, maps and ephemera, so they fit neither game media nor general film/series scope. Extending the 9x range with direct `<group>/<entry>` entries and `platform` as series/topic metadata keeps them grouped without empty platform folders, and platform edits do not move entries; general film/series libraries stay out of scope. No schema change is needed.
- **Retry resumes the same job in place, and downloads survive SQLite lock errors.** Reason: retrying a failed job used to create a new row without its GID/items, and a transient `database is locked` during progress saving failed an otherwise healthy aria2 download. Retry now resets only the failed/cancelled row to `queued` while preserving GID, per-URL items, progress and done items, reuses an existing staging folder, and the worker reattaches or re-adds the URL in the same `_inbound` folder; SQLite lock errors retry with backoff instead of failing the download, WAL is set only at init and `busy_timeout` is set first. No schema change is needed.
- **aria2 sidecar delete hooks must stay disabled.** Reason: `p3terx/aria2-pro` `delete-on-error`/`delete-on-removed`/`delete-on-unknown` hooks ran its delete script on aria2 removals and deleted partial data plus `.aria2` control files, defeating Cancel/Retry resume and violating the app's no-delete rule. The app cannot disable sidecar script hooks over RPC, so documentation and the compose example carry the deployment requirement.
- **Torrent retries verify existing pieces when the stored aria2 GID is gone or terminal.** Reason: partial data restored from a snapshot or left after a session loss may be incomplete or stale relative to its `.aria2` bitfield; trusting it could silently keep corrupt pieces. Re-adding torrent/magnet URLs with `check-integrity=true` hashes existing pieces once and re-downloads only missing/corrupt ones, while HTTP retries stay unchanged and no schema change is needed.

## Open

1. **Mail ingest — not started (stub only).** `app/mailpoll.py` contains only a module docstring; the optional IMAP fallback is not wired into the app.
2. **Migration importer — not started (stub only).** `app/importer.py` is a stub; it is likely no longer needed, and no CSV importer or dry-run is planned as long as the manual copy-and-categorize workflow suffices. The manual migration is nearly complete.
3. **Platform spelling normalization — partly done.** `app/inbound.py` reuses existing platform spellings case-insensitively during categorization, and editing `platform` in `app/entries.py` reuses an existing spelling and moves one entry. Missing: bulk rename of existing platform folders; no implementation exists.
4. **File-level metadata — not started.** No code or schema support exists; metadata remains per entry folder (`app/sidecar.py`, `app/db.py`).
5. **ROM dedup — not started.** No code exists.
6. **MiSTer views — not started.** No dedicated views exist; only generic platform/device metadata and search (`app/archive_view.py`, `app/search.py`).
7. **DOS_WIN audit — deferred, not started.** Audit existing `02_Games/DOS_WIN` entries for modern Windows content (for example `Transformers Devastation`, `Fan Games`); canonical naming is documented in SPEC section 4 (`DOS_WIN` retro through Windows 98, `Windows` modern, `Atari ST`, `GameCube_Wii`) and no platform-folder rename is planned.
8. **Dedicated MiSTer working folder — design not started.** The MiSTer AO486 core must work on a writable copy outside the archive because it modifies VHDs, boot/floppy images and saves at runtime; archive content stays immutable. Design how selected archive entries are provisioned to a separate working folder, kept in sync or refreshed, and never modified in the archive itself before pointing MiSTer at archive content.

## Known limitations

- Metadata is folder-level only: no per-file metadata, ROM-level scanning/dedup or dedicated MiSTer views.
- Mail ingest and the migration importer are stubs; migration currently requires manual copying and web-UI categorization.
- There is no built-in login or API authentication; access relies on a reverse proxy or LAN/VPN.
- One download worker processes jobs sequentially; there is no parallel download logic beyond aria2 itself.
- In-app backups cover only `CONFIG_DIR/archive.db`; the archive tree is backed up separately on the NAS, and restore is manual (stop container, replace `archive.db`, remove old `-wal`/`-shm`, start).
- Local and optional Cloud roots must share one filesystem inside one container mount; groups cannot be moved between roots and `_inbound` stays local-only, while managed `_tools` is synchronized to both roots and `_logos` is read cloud-first with local fallback.
- The USB mirror is a Windows PowerShell tool; deletions are confined to the selected target folder and mirror mode removes stale files by default.
- Archives are never extracted and user files are never deleted or overwritten by the app.
