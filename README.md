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
docker compose up -d
```

The UI and API listen on port `8049`; `GET /healthz` returns `{"status": "ok"}`.
`docker-compose.example.yml` is a template only; the real `docker-compose.yml` is not
part of the repository.

## Configuration (ENV)

| Variable | Default | Meaning |
|---|---|---|
| `ARCHIVE_ROOT` | `/archive` | archive root (may be local disk or NFS) |
| `CONFIG_DIR` | `/config` | index DB, logs, backups (local disk only, never NFS) |
| `INBOX_TOKEN` | empty | static token for `POST /api/inbox` |
| `ARIA2_RPC_URL` | `http://aria2:6800/jsonrpc` | aria2 JSON-RPC endpoint |
| `ARIA2_SECRET` | empty | aria2 RPC secret |
| `HEALTHCHECK_URL` | empty | optional ping URL |
| `PUID` / `PGID` | `1000` | runtime user inside the container |
| `TZ` | `Europe/Berlin` | timezone |
| `LOG_LEVEL` | `INFO` | log level |

## Volumes

| Container path | Purpose |
|---|---|
| `/config` | SQLite index and logs. Local volume, never NFS (SQLite locking). |
| `/archive` | Archive root with `_inbound/` and the numbered taxonomy groups. |
| `/usb` | Optional exFAT USB disk for the on-demand mirror. |

Folders starting with `_` (for example `_inbound`, `_workbench`) and Synology metadata
folders (`@eaDir`) are ignored by the scanner.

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

Build the image:

```bash
docker build -t retro-archive .
```

## License

MIT. See `LICENSE`.
