# PLAN: retro-archive

Status and decision document. Behavior is defined in `SPEC.md`. Deviations are recorded in the decision log below.

## Status

- **Done:** SPEC v0.1, repository created. Phase 0 skeleton: infrastructure, app
  skeleton with plain `sqlite3` index layer, `/healthz`, tests, README, MIT license.
- **Next:** Phase 1 proposal (migration copy script, dry-run first), then Phase 2.

## Phases

- **Phase 0, skeleton:** mirror the layout of `yt-playlist-sync` (Dockerfile with `tini` and `gosu`, `docker-entrypoint.sh`, `docker-compose.example.yml`, `.env.example`, `pyproject.toml` with ruff, `requirements*.txt`, `renovate.json`, `start-dev.sh`, `.moonweb.yml`, `.github/workflows/test.yml` and `build.yml`, `tests/`). Flat `app/` package with `main.py`, `config.py`, `paths.py`, `db.py`, `models.py`, `api.py`, `healthchecks.py`. `/healthz` endpoint. Port 8049.
- **Phase 1, collect data:** copy downloads from all PCs into `_inbound/` (no app needed).
- **Phase 2, download MVP:** `aria2.py` (RPC client), `jobqueue.py`, `runner.py`, `inbox.py` (`POST /api/inbox`), iPhone Shortcut docs, status list in the UI. Optional `mailpoll.py` afterwards.
- **Phase 3, categorize and search:** inbound view, `sidecar.py` (read/write `meta.yaml`), `scanner.py`, `search.py` (FTS5).
- **Phase 4, migration:** `importer.py` driven by `migration-plan.csv`, large collections first, dry-run by default.
- **Phase 5, USB mirror:** script with marker file and mount check, UI button later.
- **Later:** file-level metadata, ROM dedup, MiSTer views.

## Rules for the agent

1. Small, separate commits with a prefix (`feat:`, `fix:`, `docs:`, `test:`).
2. One change at a time. Run `ruff check .` and `pytest -q` before the next step.
3. Public repository: no real hostnames, IPs, tokens, personal paths or share names. `.env` is in `.gitignore`.
4. Product code never deletes or overwrites user files. Moves never overwrite.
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

## Open points

1. USB attachment point for the mirror.
2. Normalization of level-2 platform names.
