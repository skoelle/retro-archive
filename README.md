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

HTMX 2.0.11 is vendored locally under `app/static/vendor/` (Zero-Clause BSD, no CDN);
version and license are documented in `app/static/vendor/README.md`.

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
