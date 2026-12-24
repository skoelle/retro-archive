# retro-archive

Self-hosted retro download manager and archive catalog (FastAPI, aria2, SQLite FTS5).

One container, one Python process. Downloads land in `_inbound/`, the user categorizes
them into a fixed folder taxonomy, and the archive stays searchable. The filesystem is
the single source of truth: every entry is a folder with a `meta.yaml`, and the SQLite
index can be rebuilt from the tree at any time.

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
part of the repository. The example includes an `aria2` sidecar that shares the
`/archive` volume with the app.

The app has no login. Put it behind a reverse proxy (for example nginx with Authelia)
or keep it on the LAN/VPN; `POST /api/inbox` is open inside that boundary.

## Access and security

The app deliberately has no authentication of its own. Run it behind a reverse proxy
with Authelia, or inside your LAN/VPN; never expose it directly to the internet.

Anyone who can reach the API can make the server download arbitrary `http`, `https`
or `ftp` URLs, including targets on the local network (SSRF). This is acceptable in a
protected home network, but keep it in mind when exposing the port.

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
| `ARCHIVE_ROOT` | `/archive` | archive root (may be local disk or NFS) |
| `CONFIG_DIR` | `/config` | index DB, logs, backups (local disk only, never NFS) |
| `ARIA2_RPC_URL` | `http://aria2:6800/jsonrpc` | aria2 JSON-RPC endpoint |
| `ARIA2_SECRET` | empty | aria2 RPC secret (shared with the aria2 sidecar) |
| `HEALTHCHECK_URL` | empty | optional ping URL |
| `PUID` / `PGID` | `1000` | runtime user inside the container |
| `TZ` | `Europe/Berlin` | timezone |
| `LOG_LEVEL` | `INFO` | log level |

## Volumes

| Container path | Purpose |
|---|---|
| `/config` | SQLite index and logs. Local volume, never NFS (SQLite locking). |
| `/archive` | Archive root with `_inbound/` and the numbered taxonomy groups. Shared with aria2. |
| `/usb` | Optional exFAT USB disk for the on-demand mirror. |

Folders starting with `_` (for example `_inbound`, `_workbench`) and Synology metadata
folders (`@eaDir`) are ignored by the scanner.

## Downloads

Jobs are stored in SQLite and processed by one worker through aria2. Each job moves
through `queued`, `running`, `done`, `failed` or `cancelled`, and the landing page shows
the latest jobs with status, progress and error text, refreshed by local HTMX polling.

### iPhone Shortcut

1. Create a new Shortcut and enable **Show in Share Sheet** (input: URLs).
2. Add the action **Get Contents of URL**:
   - URL: `http://<your-host>:8049/api/inbox`
   - Method: `POST`
   - Request Body: `JSON`
   - Add fields: `url` = the Shortcut Input URL, and optionally `title` and `note`.
3. Share a link from Safari to the shortcut. A new job is queued and downloaded into
   `_inbound/`; a duplicate active or finished URL returns `409` with the existing
   `job_id`.

Example request body:

```json
{"url": "https://example.org/file.7z", "title": "optional", "note": "optional"}
```

### API

`POST /api/inbox` accepts a JSON body:

| Field | Required | Meaning |
|---|---|---|
| `url` | yes | download URL; only `http`, `https` and `ftp` with a host are accepted |
| `title` | no | display title (default empty) |
| `note` | no | free-form note (default empty) |
| `force` | no | boolean, default `false`; with `true`, a URL with an existing `done` job is queued again |

- A valid request queues a job and returns `202` with the job object.
- The job object contains `id`, `url`, `title`, `note`, `status`, `gid`,
  `total_bytes`, `completed_bytes`, `error`, `created_at`, `started_at`,
  `finished_at` and `files`.
- `files` is a list of paths relative to `_inbound/`. It is populated when the job
  reaches `done`; it is empty before that and for failed or cancelled jobs. Paths that
  resolve outside `_inbound/` are discarded.
- Duplicate URLs return `409` with `{"detail": "duplicate url", "job_id": <id>}`:
  - `queued` and `running` jobs always block a duplicate, even with `force: true`;
  - a `done` job blocks a duplicate unless `force: true`, which queues a new job and
    leaves the old job untouched;
  - after `failed` or `cancelled`, the URL can be submitted again without `force`.

HTMX 2.0.11 is vendored locally under `app/static/vendor/` (Zero-Clause BSD, no CDN);
version and license are documented in `app/static/vendor/README.md`.

## Inbound and archive

Open `/inbound` to categorize items in `_inbound/`:

- Direct children (files and folders) are listed with size, modification age and source.
  `.aria2` control files, symlinks and files reported by running aria2 jobs are hidden.
- Pick a platform (suggestions come from indexed entries), a kind and a target group,
  then **Categorize**.
- A single file is wrapped into a new folder named after its stem and keeps its original
  filename; a folder is moved as-is.
- The target is `<group>/<platform>/<entry folder>`. If it already exists, the app reports
  a conflict and nothing is moved.
- `meta.yaml` is written in the entry folder. Defaults for missing optional keys:
  `packaging` is `folder`, `archive` (`.zip`, `.7z`, `.rar`), `image` (`.iso`, `.img`) or
  `file`; `size_bytes` is measured; `source.url`, `title` and `notes` come from the newest
  matching finished download job when present; `source.added` is the current UTC date;
  `tags` is empty, `usb` false and `duplicate_of` null. Unknown keys in an existing
  `meta.yaml` are preserved; an invalid `meta.yaml` stops categorization before any move.
- After a successful move the entry is added to the SQLite index immediately.

The index is rebuilt from all `meta.yaml` files on startup. Folders starting with `_` or
`.` and `@eaDir` are skipped. Invalid `meta.yaml` files are logged and skipped.

## Search

Open `/search` to search titles, platforms, kinds, tags, notes and folder names. Each
word is a prefix term and all words must match. Platform and kind filters can be combined;
an empty query lists all indexed entries. Results are paginated (50 per page) with
Previous/Next controls. Typing and filter changes use HTMX fragments and update only the
result list.

## Archive

Open `/archive` for the indexed catalog overview. It groups indexed entries by top-level
group and platform with entry counts and accumulated size, and lists entries with title,
path, size, tags and notes (50 per page with Previous/Next controls).

The **Rescan** button rebuilds the index from `meta.yaml` files in the background
(`scanner.rebuild_index`). While it runs, the panel polls `/partials/archive` via HTMX
and then shows the updated indexed count. No JSON endpoints are involved.

## Troubleshooting

If aria2 is unreachable while a queued job is being started, the worker marks the job
`failed` with the error text. The same URL can be submitted again afterwards, because
failed jobs do not count as duplicates. A manual retry button is planned for later and
does not exist yet.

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

## License

MIT. See `LICENSE`.
