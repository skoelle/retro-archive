# retro-archive

Self-hosted retro download manager and archive catalog (FastAPI, aria2, SQLite FTS5).

One container, one Python process. Downloads land in `_inbound/`, the user categorizes
them into a fixed folder taxonomy, and the archive stays searchable. The filesystem is
the single source of truth: every entry is a folder with a `meta.yaml`, and the SQLite
index can be rebuilt from the tree at any time.

The archive can be presented as one merged tree across a local root (`Local`) and an
optional cloud root (`Cloud`, for example a Dropbox-synced directory). Entry folders can
be moved between the two locations with a real filesystem move; both roots must be on the
same filesystem and inside one parent Docker bind mount so the move is an atomic rename.

Normative behavior lives in `SPEC.md`, project status and decisions in `PLAN.md`.

## Quick start

```bash
cp .env.example .env
vim .env
# set ARIA2_SECRET in .env and adjust the volume paths in docker-compose.yml
docker compose up -d
```

The UI and API listen on port `8049`; `GET /healthz` returns `{"status": "ok"}`.
`docker-compose.example.yml` is a template only; the real `docker-compose.yml` is not
part of the repository. The example includes an `aria2` sidecar that mounts the local
archive root at the same container path as the app (not the cloud root). Use a dedicated aria2 instance exclusively for
retro-archive: on worker startup, all active/waiting aria2 downloads that do not belong
to one of its queued or running jobs are forcibly removed. Never point `ARIA2_RPC_URL`
at an aria2 shared with other clients or downloads.

The app has no login. Put it behind a reverse proxy (for example nginx with Authelia)
or keep it on the LAN/VPN; `POST /api/inbox` is open inside that boundary.

## Access and security

The app deliberately has no authentication of its own. Run it behind a reverse proxy
with Authelia, or inside your LAN/VPN; never expose it directly to the internet.

Anyone who can reach the API can make the server download arbitrary `http`, `https`,
`ftp` or `magnet` URLs, including trackers on the local network (SSRF). This is
acceptable in a protected home network, but keep it in mind when exposing the port.

The iPhone Shortcut must pass through Authelia as well:

- **Access rule for the inbox only:** add a reverse proxy access rule that matches only
  `POST /api/inbox`, using `bypass` or `one_factor` with HTTP Basic authentication. With
  `one_factor`, add an `Authorization: Basic ...` header to the Shortcut's
  "Get Contents of URL" action (use placeholder credentials; never commit real ones).
  All other routes stay protected as before.
- **VPN in the LAN:** alternatively, connect the iPhone through VPN and use the Shortcut
  inside the LAN without a special Authelia rule.

Examples use placeholders such as `https://retro.example.org`; keep real hostnames,
addresses and credentials out of the repository.

## Configuration (ENV)

| Variable | Default | Meaning |
|---|---|---|
| `ARCHIVE_ROOT` | `/archive` | local archive root (may be local disk or NFS) |
| `ARCHIVE_CLOUD_ROOT` | empty | optional cloud archive root on the same filesystem **and inside the same container mount** as `ARCHIVE_ROOT` (merged as `Cloud`; must not equal or nest inside `ARCHIVE_ROOT`) |
| `CONFIG_DIR` | `/config` | index DB, logs, backups (local disk only, never NFS) |
| `ARIA2_RPC_URL` | `http://aria2:6800/jsonrpc` | JSON-RPC endpoint of the dedicated aria2 instance (never shared) |
| `ARIA2_SECRET` | empty | aria2 RPC secret (shared with the aria2 sidecar) |
| `HEALTHCHECK_URL` | empty | optional ping URL |
| `PUID` / `PGID` | `1000` | runtime user inside the container |
| `TZ` | `Europe/Berlin` | timezone |
| `LOG_LEVEL` | `INFO` | log level |

## Volumes

| Container path | Purpose |
|---|---|
| `/config` | SQLite index and logs. Local volume, never NFS (SQLite locking). |
| `/work` | Example parent mount containing both archive roots (`/work/RetroArchive` and `/work/Dropbox/RetroArchive`). Keep both roots inside one mount; separate bind mounts make `rename` fail with `EXDEV`. |
| `/work/RetroArchive` | Example local archive root (`ARCHIVE_ROOT`) with `_inbound/`, `_tools/`, `_logos/` and the taxonomy groups. Shared with aria2 at the same container path. |
| `/work/Dropbox/RetroArchive` | Example optional cloud archive root (`ARCHIVE_CLOUD_ROOT`) with taxonomy groups only. No `_inbound/`, `_tools/` or `_logos/` are required there. |
| `/usb` | Optional exFAT USB disk for the on-demand mirror. |

The app defaults remain `/archive` for `ARCHIVE_ROOT`; the example uses `/work/RetroArchive`
so the local and optional cloud roots share one parent mount.

Folders starting with `_` (for example `_inbound`, `_workbench`) and Synology metadata
folders (`@eaDir`) are ignored by the scanner.

## Downloads

Jobs are stored in SQLite and processed by one worker through aria2. Each job moves
through `queued`, `running`, `done`, `failed` or `cancelled`, and the landing page shows
the latest jobs with status, a progress bar, error text and classification outcome,
refreshed by local HTMX polling. Multi-URL jobs also show which URL is currently
downloading (`URL 2 of 5`) and how many URLs are done. Downloads use
`file-allocation=none`, so NFS/SMB/share mounts
without `fallocate` support are accepted. aria2 RPC calls time out after 120 seconds;
progress polling asks only for status and byte fields (the full file list is fetched on
completion), follows aria2's `followedBy` child GID when a magnet/`.torrent` metadata
download starts the actual torrent, and retries transport errors during status polling
every 10 seconds for up to 5 minutes. After that budget is exhausted the job is marked
failed without deleting partial files or `.aria2` control files; the aria2 GID is
removed and a second job is prevented from starting while cleanup is pending. At worker
startup, active/waiting aria2 downloads that belong to no queued or running job are
removed so restored aria2 sessions cannot continue untracked or parallel downloads.
Finished jobs can be cleaned up with **Hide** or **Hide finished**; **Show hidden**
lists hidden jobs with **Restore**. Hiding only sets a UI timestamp: the job row stays
for duplicate checks and Inbound source matching, and no files are deleted. Failed and
cancelled jobs can be retried with **Retry** (same URLs, title, note, guide URL and
classification target; the old row stays) or removed with **Dismiss**; Dismiss only
deletes the job entry and never files. A completed download whose categorization
failed offers **Open inbound** for manual handling. Queued and running jobs offer **Cancel** (running asks for confirmation);
cancelling stops aria2 cooperatively but never deletes partial files, `.aria2` files
or `_inbound/` folders. Categorized jobs show **Open entry**, and job times are shown
as relative ages. The header stays sticky at the top while scrolling and uses a warm,
theme-aware surface that separates it from the page background.

### Web form

On `/`, the downloads area is a two-column grid: the left column has the **Downloads**
heading above the form, and the right column has **Latest downloads** on the same row
above the job cards. On narrow screens both columns stack.

Enter the download URL; optionally add a title, note and a **Getting
started URL**. The guide URL is stored on the job and, after automatic or manual
categorization, becomes the entry's guide source URL; its text is fetched in the
background. For a multi-file entry, enter **one URL per line** in the URL field (or
send an array as `urls` to `POST /api/inbox`): all files are downloaded sequentially
into `_inbound/<title>/`, the title is required as a safe folder name, and the folder
is categorized as one entry. `source.url` stays empty for multi-URL entries. For a
torrent, submit a single `magnet:?xt=urn:btih:...` URI or a direct `http(s)`/`ftp` URL
ending in `.torrent` (not mixed with other URLs or lines); the existing aria2 sidecar
downloads it with `seed-time=0`, `bt-save-metadata=false` and, for `.torrent` URLs,
`follow-torrent=mem`, so no seeding or leftover `.torrent` metadata remains after
completion, and the torrent's top-level folder is categorized as one entry. The form is
split into clear sections for the URL, optional title/note/guide details,
**Download again**, optional classification and the submit action. Group choices show
readable labels grouped by digit family (`01 Collections` instead of raw
`01_Collections`), kind labels are readable, and the same classification script as
`/inbound` couples `device_installation` with `12_Device_Installations` and the target
device hint. The form offers optional classification (`platform`, `kind`, `target group`):

- Leave all three classification fields empty to download into `_inbound/` and
  categorize manually later under `/inbound`.
- Set all three to move and index the downloaded item automatically when the job
  completes, using the same wrapping, `meta.yaml` defaults and conflict rules as
  `/inbound`. The **Destination** select chooses `Local` or `Cloud` (default `Local`). A single URL produces one file; multiple URLs produce the title folder
  with all files.
- **Target device (optional)** is only allowed together with all three classification
  fields. It uses the same indexed suggestions and normalization against existing
  archive devices as the inbound form.
- If automatic categorization fails (for example because the target already exists),
  the download remains `done`, the file or folder stays in `_inbound/`, and the job
  shows the categorization error for manual follow-up. If any URL of a multi-URL job
  fails, the job ends `failed`, completed files stay in the folder in `_inbound/`, and
  no automatic categorization happens.
- Partial classification selections are rejected. Duplicate URLs show the existing job
  number; for multi-URL jobs every URL is checked. Tick **Download again** to queue a
  URL whose previous job is `done`; active `queued` or `running` jobs still return a
  conflict. The same `force` behavior is available on `POST /api/inbox`.

### iPhone Shortcut

1. Create a new Shortcut and enable **Show in Share Sheet** (input: URLs).
2. Add the action **Get Contents of URL**:
   - URL: `http://<your-host>:8049/api/inbox`
   - Method: `POST`
   - Request Body: `JSON`
   - Add fields: `url` = the Shortcut Input URL, and optionally `title`, `note`,
     `guide_url`, `target_device` and the classification fields `platform`, `kind` and
     `group` (all three or none; `target_device` requires all three).
3. Share a link from Safari to the shortcut. A new job is queued and downloaded into
   `_inbound/`; a duplicate active or finished URL returns `409` with the existing
   `job_id`.

Example request body:

```json
{
  "url": "https://example.org/file.7z",
  "title": "optional",
  "note": "optional",
  "guide_url": "https://example.org/getting-started/",
  "platform": "Amiga",
  "kind": "device_image",
  "group": "11_Device_Images",
  "target_device": "Pi400"
}
```

### API

`POST /api/inbox` accepts a JSON body:

| Field | Required | Meaning |
|---|---|---|
| `url` | yes (or `urls`) | one download URL, newline-separated URLs for one multi-file entry, one `magnet:?xt=urn:btih:...` torrent URI, or one `http(s)`/`ftp` URL ending in `.torrent`; `http`, `https` and `ftp` require a host; at most 500 URLs and 2048 characters each (magnet at most 8192); magnets and `.torrent` URLs are single-URL jobs only |
| `urls` | no | JSON array alternative to `url`; provide `url` or `urls`, not both |
| `title` | no (multi: yes) | display title; for multiple URLs it must be a safe folder name (1-150 characters) and becomes the entry folder |
| `note` | no | free-form note (default empty) |
| `guide_url` | no | optional public HTTP(S) getting started page for the downloaded entry |
| `force` | no | boolean, default `false`; with `true`, a URL with an existing `done` job is queued again |
| `platform` | no | classification platform; must be combined with `kind` and `group` |
| `kind` | no | classification kind; must be combined with `platform` and `group` |
| `group` | no | target taxonomy group; must be combined with `platform` and `kind` |
| `target_device` | no | explicit target device override; only allowed with all three classification fields, at most 100 characters |
| `location` | no | classification destination, `local` (default) or `cloud`; only allowed with all three classification fields and only when `ARCHIVE_CLOUD_ROOT` is configured |

- A valid request queues a job and returns `202` with the job object. Blank lines are
  ignored in multiline `url`; duplicate URLs inside one request return `422`; a
  multi-URL title that already exists as an `_inbound/` folder returns `409`.
- The job object contains `id`, `url` (first URL), `urls` (all URLs in order), `items`
  (per-URL state objects with URL, GID, status, byte counters, error and files),
  `hidden_at`, `title`, `note`, `guide_url`, `status`, `gid`, `total_bytes`,
  `completed_bytes`, `error`, `created_at`, `started_at`, `finished_at`, `files`,
  `platform`, `kind`, `group`, `target_device`, `category_status`, `category_path`
  and `category_error`.
- `files` is a list of paths relative to `_inbound/`. It is populated when the job
  reaches `done`; it is empty before that and for failed or cancelled jobs. Paths that
  resolve outside `_inbound/` are discarded. Single-URL files land directly in
  `_inbound/`; multi-URL jobs download sequentially into `_inbound/<title>/` so `files`
  contains `<title>/<file>` paths and categorization sees one folder.
- `platform`, `kind` and `group` are all-or-nothing: set all three for automatic
  categorization after `done`, or leave all empty for manual categorization. Invalid
  or partial selections return `422`. `target_device` is optional but requires those
  three fields; it is canonicalized against existing indexed target devices when the
  item is categorized. `category_status` is `pending`, `done`,
  `failed` or `null`; automatic success fills `category_path`, while failure fills
  `category_error` and leaves the item in `_inbound/`. Pending categorization is retried
  after restart.
- Duplicate URLs return `409` with `{"detail": "duplicate url", "job_id": <id>}`; for
  multi-URL jobs any matching URL blocks the request:
  - `queued` and `running` jobs always block a duplicate, even with `force: true`;
  - a `done` job blocks a duplicate unless `force: true`, which queues a new job and
    leaves the old job untouched;
  - after `failed` or `cancelled`, the URL can be submitted again without `force`.
- `guide_url` follows the download through automatic or manual categorization. The entry
  keeps the source URL even if fetching the text fails; retry on the entry page.

HTMX 2.0.11 is vendored locally under `app/static/vendor/` (Zero-Clause BSD, no CDN);
version and license are documented in `app/static/vendor/README.md`.

## Inbound and archive

Open `/inbound` to categorize items in `_inbound/`:

- Direct children (files and folders) are listed with size, modification age and source.
  `.aria2` control files, `.DS_Store`, `@eaDir`, `#recycle`, symlinks and files reported
  by running aria2 jobs are hidden; a multi-URL job's staging folder is hidden as a
  whole while it is running. Other names starting with `_` or `.` are listed.
- `_inbound/` is created at startup and recreated on demand before every download and
  whenever `/inbound` is read, so it can recover if removed while the app is running.
- Active aria2 checks for `_inbound/` run concurrently with a short 2-second timeout;
  if aria2 is slow or unreachable, the page still loads and multi-URL staging folders
  stay hidden. Folder sizes are cached briefly, and the scan runs off the request event
  loop so large inbound folders do not freeze the rest of the app.
- Pick a destination (`Local` or `Cloud`, default `Local`), a platform (suggestions come
  from indexed entries), a kind and a target group, then **Categorize**. Inbound itself
  always lives in the local root's `_inbound/`. Group choices show readable `01 Collections`-style labels grouped
  by digit family, and kind labels are readable; explicit placeholders prevent accidental
  first-option selection. Selecting `device_installation` automatically selects
  `12_Device_Installations` (and vice versa), and **Target device** is marked required for
  device installations while remaining optional otherwise. On errors the affected item
  keeps all submitted values and is highlighted, so only the problem needs fixing.
- A single file is wrapped into a new folder named after its stem and keeps its original
  filename; a folder is moved with its contents. Leading `_`, `.` and spaces are removed
  from the target entry folder name so the scanner indexes it; if nothing remains, the
  item is rejected without moving anything.
- The target is `<group>/<platform>/<entry folder>`. If it already exists, the app reports
  a conflict and nothing is moved.
- `meta.yaml` is written in the entry folder. Defaults for missing optional keys:
  `packaging` is `folder`, `archive` (`.zip`, `.7z`, `.rar`), `image` (`.iso`, `.img`) or
  `file`; `size_bytes` is measured; `source.url`, `title` and `notes` come from the newest
  matching finished download job when present; `source.added` is the current UTC date;
  `target_device` is the explicit value when supplied, otherwise `null`; `tags` is
  empty, `no_usb` false and `duplicate_of` null. Unknown keys in an existing `meta.yaml`
  are preserved; an invalid `meta.yaml` stops categorization before any move.
- After a successful move the entry is added to the SQLite index immediately.
- Downloads started with all three classification fields on `/` or `POST /api/inbox`
  use the same move and metadata rules automatically after completion. If that fails,
  the item stays here and the job list shows the error.

The index is rebuilt from all `meta.yaml` files on startup. Folders starting with `_` or
`.` and `@eaDir` are skipped. Invalid `meta.yaml` files are logged and skipped.

### Getting started guides

Click an entry in `/archive` or `/search` (or open `/archive/entry?path=...`) to read
its getting started or installation guide and add one later.

- The guide is stored as plain UTF-8 text inside the entry folder (`GETTING_STARTED.txt`
  or later `GETTING_STARTED-N.txt`) with its source URL and timestamp in
  `meta.yaml` under `getting_started`. Because it lives in the entry folder, USB mirrors
  copy it automatically.
- **Fetch guide** downloads a public HTTP(S) page, extracts the readable main text
  (headings, paragraphs, lists, tables and notes) and shows it as an editable preview.
  Nothing is written until **Save guide** is clicked. If extraction fails or is poor,
  paste or edit the text manually; the source URL remains required.
- Pages that require JavaScript are not rendered. Only HTML, XHTML and plain text are
  accepted; localhost, private/link-local/reserved addresses and redirects to them are
  rejected.
- A new save never overwrites an existing guide file: it creates the next free filename,
  updates `meta.yaml` under the entry lock and refreshes the index badge.
- The optional **Getting started URL** on the download form or `guide_url` in
  `POST /api/inbox` attaches the source URL during categorization and fetches the text
  in the background. A fetch failure leaves the download and categorization successful
  and keeps the URL for a retry on the entry page.
- Guide content is plain text (HTML is never rendered) and is not part of full-text
  search.

## Search

Open `/search` to search titles, platforms, kinds, target devices, tags, notes and
folder names. Each word is a prefix term and all words must match. Platform, kind,
device, location (**All** / **Local** / **Cloud**) and USB mirror filters (**All** /
**Included** / **Excluded**) can be combined; an empty query lists all indexed entries.
Results show a location badge, a `Conflict` badge when the same relative entry path exists
in both locations, a device badge when `target_device` is set, a `No USB` badge when the
entry is excluded from the USB mirror, a `Guide`/`No guide` badge, and are paginated
(50 per page) with Previous/Next controls.
Typing and filter changes update the results via HTMX and keep the browser URL in sync;
**Clear filters** resets the search. Clicking an entry opens its detail page and
remembers the search as **Back to results**.

## Platform and device logos

Logos live in the archive, never in the repository or container image. Drop them into
`<ARCHIVE_ROOT>/_logos/` using one file per platform or device:

```
_logos/
  platforms/
    amiga.svg
    atari-st.png
  devices/
    mister.png
    the-a1200.webp
```

- Supported formats and priority for the same normalized name: `.svg` > `.webp` > `.png` >
  `.jpg`/`.jpeg`.
- Filenames match case-insensitively and ignore spaces and punctuation, so
  `Atari ST`, `atari_st` and `atari-st.png` belong together.
- Device logos match directly by normalized filename; there is no separate device alias
  configuration.
- Logos appear in `/archive` group overview/headings, entry cards (large at the bottom
  right) and device badges, and in `/search` results next to platforms and device badges.
  Missing logos simply render without an image; unknown files, symlinks and hidden names
  are ignored.
- The `_logos/` folder starts with `_`, so the scanner skips it. Changes are picked up
  without a restart; no `meta.yaml` or index entry is needed.

## Device images

`device_image` entries can carry a `target_device` (for example `MiSTer`, `Pi400` or
`The A1200`). Target devices are ordinary entry metadata just like platforms: the
distinct indexed values form the known device list and suggestion source. There is no
separate `devices.yaml`; files left from older installations are ignored.

Non-empty `target_device` inputs are trimmed, limited to 100 characters without control
characters, and matched case-insensitively ignoring punctuation and spaces against
existing archive devices. For example, entering `the-a1200` reuses `The A1200` when that
value already exists; the first spelling of a new device is kept. Missing
`target_device` stays `null`; nothing is derived automatically from paths, titles or
URLs. The download and inbound forms offer indexed devices as suggestions, and
`/archive/edit` can always change the value later.

### Device installations

`12_Device_Installations` holds complete emulator or tool installations with their data
on a target device rather than disk images. Entries use
`12_Device_Installations/<target_device>/<entry>` with `kind: device_installation`,
a required `target_device` (for example `macOS`) and `platform` naming the emulated
system where applicable (for example `Amiga` or `Arcade`). The target device is the
level-2 folder; changing the platform metadata leaves the entry in place, while
changing `target_device` moves it to the new device folder.

### Device backfill

Existing entries are not changed automatically. Open **Admin** (`/admin`) and click
**Preview device backfill** to scan `meta.yaml` files without writing anything. The
preview lists every `device_image` entry with a missing `target_device` and unreadable
metadata. Each row shows its location, has an editable device field with suggestions from indexed
archive devices, and blank fields are skipped. **Apply assignments** writes only the submitted
values, preserves unknown `meta.yaml` keys, never overwrites an existing
`target_device`, reports per-entry failures and updates the index. Startup and **Rescan**
never write metadata.

## Admin

Open `/admin` for operational status and maintenance:

- **System status** shows overall health, each configured archive root with existence,
  writability and indexed entry count, config and database paths, database readiness,
  indexed entry count and aria2 reachability with active/waiting counts. The aria2 check uses a short timeout and only
  reports whether the RPC endpoint is reachable; secrets are never shown.
- **Index** shows the indexed count, last scan timestamp, Rescan messages, metadata
  issues from invalid or unreadable `meta.yaml` files, and location conflicts where the
  same relative entry path exists in both `Local` and `Cloud`. **Rescan** rebuilds the index from
  `meta.yaml` files in the background and polls `/partials/admin` via HTMX while
  running. A failed scan or missing archive root keeps the existing index.
- **Devices** lists the distinct `target_device` values from indexed entries with their
  entry counts. These values are maintained on the entries themselves and used as
  suggestions throughout the UI. If different spellings normalize to the same device
  name (for example `MiSTer` and `mister`), **Possible spelling variants** lets you pick
  the spelling to keep and merge the others after confirmation; metadata unknown keys
  are preserved, index rows are refreshed, and device-installation folders are moved
  conflict-safely when needed. Errors are reported per entry and no files are deleted.
- **Device backfill** lives here as described under **Device images**.

## Archive

Open `/archive` for the indexed catalog overview merging `Local` and `Cloud`. It groups
indexed entries by top-level group and platform with entry counts and accumulated size,
and lists entries with title, location badge, conflict badge when the same path exists in
both roots, device badge (when set), guide badge, path, size, tags and notes (50 per page
with Previous/Next controls). The entry list offers an **All / Local / Cloud** location
filter. Opening an entry shows its location and, when both roots are configured, a
**Move to Cloud** or **Move to Local** action that atomically moves the entry folder on
the same filesystem inside the same container mount; existing target entries are never
overwritten, and conflicts are reported without moving anything. Clicking a group card filters the listing to that group with an
**All entries** reset link. Opening an entry from a filtered archive keeps that view in
the entry's **Back to results** link, including the highlighted platform anchor or
entries-section anchor. Clicking a group name filters to the whole group; clicking a
platform row keeps all group entries visible, highlights that platform in the overview
and entry list, and jumps directly to its heading (including the correct later page for
large groups). The highlight stays active through pagination and can be
removed with **Clear highlight** while keeping the group, or together with the group via
**All entries**. Clicking an entry opens its detail page with metadata, the contents
browser and the getting started guide; **Edit metadata** remains its own action.

The entry **Contents** section is a read-only browser of the entry folder: directories
are navigable with breadcrumbs, files show sizes, and only `.DS_Store`, `@eaDir`,
`#recycle`, `meta.yaml` and symlinks are hidden. Names starting with `_` or `.` (for
example `_Soundtrack/_bonus.mp3`) remain browsable and playable when allowlisted.
Use **Filter this folder** for live case-insensitive name filtering and **Sort** for
folders-first A–Z or Z–A order; filter, sort and page stay in the URL, and the filter
works on the cached folder scan without re-reading the disk. Every file has a
**Download** action (served as an attachment); allowlisted audio/video files open an
inline player when you click their name. Listings scan names/types without per-file
`stat` and fetch sizes only for the visible page. A disposable in-memory cache keyed by
directory identity/mtime/size makes repeat views fast; large folders are scanned in a
background thread with a short wait, showing
`Contents listing is being prepared for this large folder; try again shortly.` until the
next attempt uses the cached listing. Browsers without a plugin cannot play every media
codec (for example some `.mkv` files); use the **Open media** or **Download** links in
that case.

`54_Documentation` holds retro books, manuals, hardware/software documentation and
retro magazines, organized as `54_Documentation/<platform>/<entry>` with the subject
platform (or `General` for cross-platform works) and kinds `book`, `documentation`
or the existing `magazine`. General non-retro books and documentation do not belong
in the archive.

`91_media` holds only retro-game videos (for example intros and trailers) and
retro-game music (soundtracks). Films, series, concerts and other non-retro media do
not belong in the archive. Playback in the contents browser is read-only: only
allowlisted audio and video formats are served inline, with no uploads, changes or
transcoding.

`92_Event_Photos` holds photos of retro fairs and community meetups, organized as
`92_Event_Photos/Fairs/<entry>` or `92_Event_Photos/Meetups/<entry>` with
`kind: photos`. Entry names usually combine event and year (for example
`Revision 2025`). Private retro photo collections and general non-event photos do
not belong in the archive.

The archive page focuses on browsing and group filters. Index **Rescan** and device
backfill live under **Admin** (`/admin`). Group filters stay active through pagination
and HTMX polling.

## Edit metadata

Opening **Edit metadata** from an entry keeps its validated search/filtered-archive
`return_to` context. Cancel returns to the entry page with that context, and a successful
save opens the updated entry with **Entry updated.** and the same **Back to results**
link, even when the folder moved.

Each entry has an **Edit metadata** link (also on `/archive/entry`) to
`/archive/edit?path=...`.
The form is grouped into Core metadata, Organization and Options sections; kind and
packaging show readable labels, and target device is marked required for
device-installation entries. It edits `title`, `kind`, `packaging`, `target_device`,
`tags` (comma separated), `notes`, `duplicate_of`, `no_usb` and `needs_extract`. The `platform`, folder path, size,
source and `schema` are read-only, and unknown keys in `meta.yaml` are preserved.
`target_device` offers known indexed devices as suggestions and accepts any value.

Invalid values or invalid existing `meta.yaml` files leave the file unchanged. A valid
save writes `meta.yaml` atomically, refreshes the SQLite/FTS5 index immediately and
returns to `/archive` with a confirmation. Categorizing new items reuses an existing
platform's spelling case-insensitively; renaming existing platform folders remains a
migration task.

## USB mirror (Windows)

Entries are included in the mirror by default. Exclude one directly from `/archive`,
`/search` or `/archive/entry` with **Exclude from USB** / **Include in USB** (this
writes only the `no_usb` flag in `meta.yaml` and updates the index immediately); the
same flag remains editable under **Edit metadata** as **Exclude from USB mirror**. Use
the **USB mirror** filter **All** / **Included** / **Excluded** in `/archive` and
`/search` to review exclusions before mirroring.

The archive is mirrored manually to an exFAT USB drive on a Windows PC with
`scripts/usb-mirror.ps1` and `scripts/usb-mirror.cmd` (PowerShell 5.1 and robocopy, no
WSL, Bash or rsync). By default the mirror merges `Local` and `Cloud` (`-Overlay all`)
and includes deletions; use `-Overlay local` or `-Overlay cloud` for one root and
`-NoDelete` for copy/update only. Entries with `no_usb: true` in `meta.yaml` are skipped
by default; pass `-IncludeNoUsb` to mirror them as well. Without `-Apply` only the
single analysis pass runs and nothing is written.

### Setup

1. Start or update the container. The image includes `scripts/usb-mirror.ps1`, the
   generic `scripts/usb-mirror.cmd` starter and the mode launchers
   `scripts/usb-mirror-all.cmd`, `usb-mirror-local.cmd`, `usb-mirror-cloud.cmd`,
   `usb-mirror-usbonly.cmd` and `usb-mirror-analyze.cmd`; on startup the app creates
   `<archive-root>\_tools\` and writes or updates all managed files there. They are
   managed by the container, so local edits are overwritten on image updates; other
   files in `_tools` stay untouched. If the archive is not writable or a destination is
   a symlink or directory, the app logs a warning and still starts. For a setup without
   the container, copy all USB mirror scripts to `<archive-root>\_tools\` manually.
2. Create the marker file once in the root of the USB drive: `.retro-archive-usb` by
   default, or another simple file name passed with `-Marker`. If the marker is missing
   on the selected drive, the first interactive run asks
   `Marker file not found: ... Create it? (y/N)` (default `N`) after the source and
   target checks and creates the empty file only on `y`.
3. Insert the drive and double-click `usb-mirror.cmd`, or run the script with
   parameters, for example:

```powershell
.\usb-mirror.cmd -Drive E -Overlay all -UsbOnly -Apply
```

`-Overlay all` (default) mirrors the union of `Local` and `Cloud`; an entry path that
exists in both roots aborts with a conflict list instead of overwriting. `-Overlay local`
and `-Overlay cloud` mirror one root only. The cloud path defaults to the sibling
`Dropbox\RetroArchive` next to the local source (for example
`..\Dropbox\RetroArchive`); pass `-CloudSource <path>` to override it.

Without `-Drive`, the script queries only local fixed and removable drives with a
server-side `DriveType` filter and lets you pick one by letter. It probes the marker
first: when exactly one drive has the marker, only that drive is queried and shown with
its letter preselected (Enter accepts it); otherwise all eligible drives are listed and
a unique marker drive is preselected. Network drives, the Windows system drive and the
source drive are not listed. The default source is the parent folder of the script
(`<archive-root>`); `-Source <path>` overrides it.

The default target folder is `<DriveRoot>\RetroArchive`; all mirrored paths, including
`-UsbOnly` entries, live below it. The marker stays in the drive root. The `.cmd`
starter pauses at the end so messages and errors remain visible.

### Mode launchers (double-click)

The synchronized `.cmd` files below run fixed modes; double-click one, or pass extra
options such as `-Drive E`, `-Marker <name>`, `-Source <path>`, `-CloudSource <path>` or
`-TargetFolder <name>` after the launcher name. Without `-Drive`, they ask for the drive.
Every launcher pauses at the end so output and errors remain visible.

| Launcher | Mode |
|---|---|
| `usb-mirror-all.cmd` | Local + Cloud merged, full mirror including deletions |
| `usb-mirror-local.cmd` | Local only, full mirror including deletions |
| `usb-mirror-cloud.cmd` | Cloud only, full mirror including deletions |
| `usb-mirror-usbonly.cmd` | Local + Cloud merged, entry folders only (respecting `no_usb`), including deletions |
| `usb-mirror-analyze.cmd` | Local + Cloud analysis only, writes nothing |

`usb-mirror.cmd` remains the generic pass-through starter for custom combinations.

### Parameters and safety

- Default behavior is analysis without writing: one planning pass scans the selected
  roots, target entries and loose content, prints the robocopy `/L` preview and the
  stale-entry/loose plan, and exits. `-Apply` runs the planned tasks once without any
  further prompts (drive selection still asks if `-Drive` is omitted).
- The default mode is a full mirror including deletions (`/MIR`). Pass `-NoDelete` for
  copy/update only (`/E`). `-Delete` is accepted for compatibility and means the same as
  the default.
- Deletions are limited to `<DriveRoot>\<TargetFolder>`; files elsewhere on the drive
  and the marker in the drive root are never touched. Mirror mode refuses when the
  source looks empty, and at least one explicit decision is built into the analysis:
  the preview lists stale entries/files/folders before `-Apply` writes anything.
- With `-Overlay all`, entry folders from both roots are mirrored as separate per-entry
  jobs (so a second root cannot delete the first root's entries), conflict paths abort
  before any write, and loose files/folders outside entries are copied/updated and
  stale loose target items removed in mirror mode. Entries with `no_usb: true` are
  skipped and treated as stale in mirror mode. `-UsbOnly` mirrors only entry folders
  (no loose files), also respecting `no_usb`; `-IncludeNoUsb` overrides the exclusion
  in every mode. In mirror mode target entries not in the current selection are
  removed after the same analysis pass.
- `-TargetFolder <name>` sets the folder below the drive root (default `RetroArchive`).
  It must be a simple folder name without path separators, wildcards, `..` or
  reserved Windows device names (`CON`, `PRN`, `AUX`, `NUL`, `COM1`-`COM9`,
  `LPT1`-`LPT9`). The folder is created when `-Apply` runs, never during analysis.
- `-Overlay all|local|cloud` selects the merged archive (default `all`) or one root.
  `-CloudSource <path>` overrides the cloud root; its default is the sibling
  `Dropbox\RetroArchive` of the local source.
- `-UsbOnly` copies only entry folders whose top-level `meta.yaml` does not contain
  `no_usb: true` (simple text match, no YAML module), filtered across the selected
  roots; loose files outside entries are not touched. No matches prints a message,
  exits 0 and changes nothing.
- `-IncludeNoUsb` disables the `no_usb: true` exclusion and includes those entries in
  default, `-UsbOnly`, and single-overlay mirror runs.
- `-Drive <letter>`, `-Marker <name>`, `-Source <path>`, `-CloudSource <path>` and
  `-TargetFolder <name>` configure drive, marker, local source, cloud source and target
  folder.
- Without `-Drive`, local drives are read from `Win32_LogicalDisk` with a server-side
  filter for `DriveType` 2 and 3 only and shown with letter, volume name, filesystem,
  size, free space and marker status. `DriveType` 4 network drives, `$env:SystemDrive`
  and the source drive are hidden. Marker presence is probed first; with exactly one
  marker drive only its details are queried. If no eligible drive exists, the script
  prints `No eligible local drives` and exits with code 1.
- Before every write the drive must exist, the marker must exist in the drive root, and
  the source must contain `_inbound` or at least one entry with `meta.yaml`; errors abort
  without changes. If the marker is missing on the selected drive, the script asks
  `Marker file not found: ... Create it? (y/N)` (default `N`) after the source and
  target checks; only `y` creates an empty marker file in the drive root without
  overwriting an existing path. The script also refuses to run when the target folder is
  on the same drive as the source or when source and target paths overlap or are nested
  inside each other. The source scan is computed once per run and reused.
- Excluded directories: `@eaDir` as a bare name at every level (Synology metadata).
  At the archive root only: every direct child whose name starts with `_` (read at
  runtime, for example `_inbound` and `_tools`) and `#recycle`. Other nested folders
  inside entries (such as `__MACOSX`, `_extras`, or a nested `#recycle`) are copied. At
  the USB drive root, `System Volume Information` and `$RECYCLE.BIN` remain in the
  exclude list by full path (harmless outside the target folder). The marker is
  protected with `/XF`; symlinks and junctions are not copied.
- robocopy runs with `/FFT /XJ /R:1 /W:1 /DCOPY:T /COPY:DT /NP` for exFAT; `/E` and
  `/MIR` only apply inside the target folder. Exit codes 0 to 7 are success; 8 or higher
  is an error and the script exits non-zero. Loose files outside entries are verified
  by size and timestamp and copied with preserved last-write time.

### Manual Windows test checklist

Use a temporary test folder as `<archive-root>` and an expendable exFAT USB drive:

1. Create a test folder with `_inbound\loose.txt`, `_skip\skip.txt`, `@eaDir\thumb.dat`,
   `#recycle\old.bin`, an entry `01_Collections\TestPlatform\UsbEntry\meta.yaml` with
   `no_usb: false`, and an entry `01_Collections\TestPlatform\LocalEntry\meta.yaml`
   with `no_usb: true`; put files in both entries, including `UsbEntry\_extras\keep.txt` and
   `UsbEntry\@eaDir\thumb.dat`. Start the app so `usb-mirror.ps1` and
   `usb-mirror.cmd` are synchronized to `<archive-root>\_tools\` (or copy them there
   manually for a standalone test).
2. On the USB drive create the marker `.retro-archive-usb` in the drive root and an
   extra file `stale.txt` in the drive root; do not create `RetroArchive` yet. Note the
   drive letter (for example `E`).
3. Double-click `usb-mirror.cmd`: the drive list shows the drive with volume name,
   filesystem, size, free space and marker status, and the marker drive is preselected.
   Press Enter, check the one `/L` analysis output: the drive stays unchanged and
   `RetroArchive` is not created (analysis-only without `-Apply`).
4. Run `usb-mirror.cmd -Drive E -Apply -UsbOnly`: `E:\RetroArchive` is created and only
   `UsbEntry` is copied below it, including its nested `_extras\keep.txt` but not
   `UsbEntry\@eaDir`; `LocalEntry` (`no_usb: true`) is absent, `_inbound`, `_skip`,
   `_tools`, root `@eaDir` and root `#recycle` are not copied, and the marker and
   `stale.txt` remain in the drive root.
5. Add an extra file to a copied entry below `E:\RetroArchive`; run
   `usb-mirror.cmd -Drive E -Apply -UsbOnly`: the analysis lists it as stale and removes
   it without prompts. Run `-NoDelete` to check the extra file remains. Set
   `no_usb: true` on one entry and rerun `-Apply -UsbOnly`: that entry is removed as
   stale; rerun with `-IncludeNoUsb` to check it is copied again.
6. Add a stale loose file and empty folder outside entries under `E:\RetroArchive` and
   run `usb-mirror.cmd -Drive E -Apply` with `-Overlay all`: they are listed and removed;
   marker and `stale.txt` at the drive root remain. Check invalid `-TargetFolder` values
   (path separator, wildcard, `..`, `CON`, `COM1`), missing marker, non-mount
   drive/letter, source on the target drive, overlapping source/target paths, empty
   source, and `-UsbOnly` when all entries have `no_usb: true` (message, exit 0, no
   deletion). Also check a run from `usb-mirror.cmd` pauses at the end so errors stay
   readable.

## Troubleshooting

Robocopy error 87 (`Falscher Parameter` / invalid parameter) while changing file
attributes on the USB mirror means the source file carried an attribute exFAT cannot
store (for example sparse, offline or compressed). The mirror uses `/COPY:DT`, so data
and timestamps are copied without source attributes; update `_tools\usb-mirror.ps1` via
the container if you still see this error.

If aria2 is unreachable while a queued job is being started, the worker marks the job
`failed` with the error text. The same URL can be submitted again afterwards, because
failed jobs do not count as duplicates. A manual retry button is planned for later and
does not exist yet.

`aria2 error 17: fallocate failed` means the archive filesystem does not support
preallocation; the app already requests `file-allocation=none` for every download, so
update the container if you see it. Check `_inbound/` for a leftover zero-byte file or
control file from the failed attempt before retrying, since the app never deletes
files on its own.

Some download sources throttle or reject aria2's default User-Agent. If a download
starts but stays at a few KB/s while the same URL is fast in a browser, set a
`user-agent=` line (for example `user-agent=Mozilla/5.0 ...`) in the aria2 sidecar's
`aria2.conf` inside the mounted `/config` volume (for example
`/srv/docker/retro-archive/aria2/aria2.conf` on the host), restart the aria2 container
and submit the URL again. The partial file and `.aria2` control file are kept, so
aria2 resumes the download; the app never overrides the User-Agent per request.

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt

ARCHIVE_ROOT=./.dev/archive CONFIG_DIR=./.dev/config \
  .venv/bin/uvicorn app.main:app --reload --port 8049
```

Open `http://localhost:8049/` for the landing page and `http://localhost:8049/healthz`
for the health check. Keep `CONFIG_DIR` on a local volume, never NFS: SQLite locking
does not work reliably over NFS.

## Development

```bash
.venv/bin/ruff check .

.venv/bin/pytest -q

./start-dev.sh          # temp dirs, port 8049
./start-dev.sh --fresh  # wipe temp data first
```

Tests use the in-memory fake aria2 in `tests/fixtures/fake_aria2.py`, never the network.

Build the image:

```bash
docker build -t retro-archive .
```

The CI image build injects `APP_COMMIT` (Git SHA) and `APP_BUILD_TIME` (UTC); the
footer and Admin → System status show the short version and build time so you can
verify which image is running. Local builds show `Version dev`. Static assets use
the same short version as a cache-busting query string, and HTML responses are sent
with `Cache-Control: no-cache`.

Optionally, a successful image push can notify a Watchtower HTTP API endpoint (for
example `.../watchtower/nas/v1/update?container=retro-archive`) to restart the
container: add the repository secrets `WEBHOOK_URL` and `WEBHOOK_TOKEN`. The build
workflow then sends a `POST` with an `Authorization: Bearer <token>` header and waits
(up to 10 minutes) for the response. The response body is not logged; only the HTTP
status, `summary.updated` and `summary.failed` are reported. A non-200 response or
`summary.failed > 0` fails the step, while `summary.updated = 0` emits a warning.
Secrets are never printed. Without the secrets nothing is sent.

## License

MIT. See `LICENSE`.
