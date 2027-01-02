# Screenshots

All screenshots below are generated from a deterministic, fictional demo archive. No
real archive content, hostnames, credentials or personal paths are used; every entry
URL points to `example.org`.

The captures use a 1440×900 viewport, the light theme, `en-US` locale, UTC timestamps
and the 2026-12-31 demo content.

## Archive overview

![Archive overview showing groups, platforms and location filters](docs/screenshots/ui/01-archive.png)

The Archive page (`/archive`) with 22 indexed demo entries across Local and Cloud:
group family cards with platform logos and sizes, location/USB filters, quick filters
and entry counts.

## Entry details

![Entry details with metadata, badges, contents listing and guide](docs/screenshots/ui/02-entry.png)

An entry page (`/archive/entry?path=01_Collections/Amiga/Amiga%20Demo%20Collection`)
showing metadata, source URL, tags, notes, USB and location actions, the read-only
contents listing and the start of the getting-started guide.

## Search

![Full-text search results with highlighted matches](docs/screenshots/ui/03-search.png)

Search (`/search?q=amiga`) with FTS matches highlighted in titles, platforms, paths,
tags and notes, plus platform, kind, device, location and USB filter controls.

## Inbound

![Inbound items with categorization forms](docs/screenshots/ui/04-inbound.png)

The Inbound page (`/inbound`) with unfiled files and folders in `_inbound/`, source
job links and per-item categorization forms for destination, platform, kind, target
group and optional target device.

## Downloads

![Download form and job cards with running, queued, done and failed states](docs/screenshots/ui/05-downloads.png)

The landing page (`/`) scrolled to Downloads: URL form with optional categorization
and job cards covering a running download with speed and ETA, a queued multi-URL job
with auto-categorization, finished jobs waiting in Inbound or categorized into an
entry, and a failed categorization.

## Admin

![Admin system status, index, backups and device list](docs/screenshots/ui/06-admin.png)

Admin (`/admin`) with health status, Local and Cloud roots, index count, build version,
aria2 status, rescan controls, backup schedule with the seeded snapshot, and target
devices derived from the index.

## Demo data and reproducibility

The screenshot generator lives in `tools/screenshots`:

- `demo_data.py` creates a clean temporary environment with:
  - 20 Local entries and 2 Cloud entries across the archive taxonomy, with fixed
    fictional titles, notes, tags, `example.org` URLs and realistic sizes;
  - generated SVG platform and device logos under `_logos/`, five getting-started
    guides and sparse placeholder files for the contents listing;
  - three `_inbound/` items with relative modification times;
  - seven seeded download jobs (`running`, queued multi-URL, done, done with failed
    categorization, failed) and a valid SQLite backup snapshot;
  - a rebuilt search index from `meta.yaml` files via the normal scanner.
- `capture.py` starts the app with `create_app(..., start_background=False)` and a
  static aria2 stub, so no worker, network request or real aria2 sidecar changes the
  demo state. It then captures the six pages with Playwright Chromium.

Install the optional screenshot tooling (not needed for runtime or CI) and regenerate
all images:

```bash
.venv/bin/pip install -r requirements-screenshots.txt
.venv/bin/python -m playwright install chromium
.venv/bin/python -m tools.screenshots
```

The default work directory is `/tmp/retro-archive-screenshots` (or the platform temp
directory) and is cleaned up after a successful run. Useful options:

```bash
# write to another directory
.venv/bin/python -m tools.screenshots --output /tmp/out

# keep the generated demo archive for inspection
.venv/bin/python -m tools.screenshots --work-dir /tmp/retro-demo --keep
```

`tests/test_screenshot_demo.py` verifies that two builds produce the same demo tree
and database rows, that rebuilding in place works, that all metadata URLs are
fictional `example.org` URLs and that expected entries, guides, jobs and backups
exist. The screenshots are committed assets and are not rebuilt in CI; exact pixels
depend on the pinned Playwright/Chromium version and installed system fonts.
