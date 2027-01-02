# AGENTS.md

## Project

`retro-archive`: self-hosted service (one container, one Python process) that downloads retro files via aria2 into `_inbound/`, lets the user categorize them into a fixed folder taxonomy, and keeps a searchable index of the archive.

- The filesystem is the single source of truth. Every entry is a folder with a `meta.yaml`.
- SQLite (FTS5) is a disposable index, rebuilt by scanning the archive.
- Archives are never extracted. User files are never deleted or overwritten.
- No login in the app. Access is controlled outside the app by a reverse proxy (e.g. nginx/Authelia) or LAN/VPN; `POST /api/inbox` is open inside that boundary.

**Language rule:** code, comments, tests, README, SPEC, PLAN, AGENTS and UI texts are English.

## Architecture

```
FastAPI (app/main.py, lifespan)
|-- Job queue (app/jobqueue.py): DB-backed, one worker
|     `-- Runner (app/runner.py) -> aria2.py (JSON-RPC client, pure helpers)
|     `-- Optional category intent -> inbound.categorize_item() after download done
|-- Inbox (app/inbox.py): open POST /api/inbox; app/mailpoll.py is an unwired optional IMAP stub
|-- Inbound (app/inbound.py): lists _inbound/, categorizes moves, meta defaults
|-- Entries (app/entries.py): loads/updates meta.yaml, refreshes index rows
|-- Guides (app/guides.py): per-entry getting started text files, safe URL fetch/extract
|-- Contents (app/contents.py): read-only entry directory listing and media resolution
|-- Logos (app/logos.py): read-only platform/device logos from cloud _logos (preferred) or local _logos
|-- Backfill (app/backfill.py): explicit preview and per-entry device assignments
|-- Backup (app/backup.py): nightly SQLite snapshot of CONFIG_DIR/archive.db, rotation, catch-up scheduler
|-- Sidecar (app/sidecar.py): read/write meta.yaml
|-- Locations (app/locations.py): local/cloud roots from ARCHIVE_ROOT/ARCHIVE_CLOUD_ROOT
|-- Scanner (app/scanner.py): rebuilds the index from meta.yaml in available roots
|-- Search (app/search.py): FTS5 queries and target-device canonicalization
|-- Archive view (app/archive_view.py): digit-range/group/platform view models
|-- Importer (app/importer.py): stub only; migration currently runs manually via _inbound and the web UI
|-- REST API (app/api.py) + UI (Jinja2 templates, HTMX, app/static/)
`-- DB (app/db.py + app/models.py): SQLite on a local volume (locations in entries/jobs)
```

Data flow rule: `aria2.py`, `sidecar.py`, `contents.py` and `archive_view.py` have no DB access. DB logic lives in `jobqueue.py`, `scanner.py`, `search.py`, `inbound.py`, `entries.py`, `guides.py` (index refresh after guide saves) and `api.py`. `backup.py` opens only isolated source/target connections for the SQLite online backup API and never reads archive roots or logs.

Locations rule: `local` is `ARCHIVE_ROOT`; optional `cloud` is `ARCHIVE_CLOUD_ROOT` on the same filesystem and inside the same container mount (one parent bind mount), merged in the catalog. Entry moves between them are conflict-safe `os.rename`; same `(location, path)` in both roots is shown as a conflict, never silently merged. `_inbound` stays local-only. Managed `_tools` scripts are synchronized into both roots (local remains the launcher default); `_logos` is read cloud-first with local fallback.

## Commands

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt

.venv/bin/pytest -q
.venv/bin/ruff check .

ARCHIVE_ROOT=./.dev/archive CONFIG_DIR=./.dev/config \
  .venv/bin/uvicorn app.main:app --reload --port 8049

docker build -t retro-archive .
```

Use `vim` in all examples, never `nano`.

## Tests

- Use a fake aria2 (`tests/fixtures/fake_aria2.py`), never the real network.
- All paths go through `tmp_path`, no fixed directories.
- API tests: `TestClient(create_app(cfg, start_background=False))`.
- Test fixtures build small sample archive trees (including a lone zip, a folder with many files and an image); search and index tests use the FTS5 schema.

## Hard rules

1. **Never delete or overwrite user files.** Moves fail on conflict. Duplicates are only flagged. Exception: backup rotation may delete only its own old `archive-????????-??????.db` files in `BACKUP_DIR`.
2. **Never extract archives.**
3. **meta.yaml is only written on explicit user action.** Manual categorize/edit, device backfill assignment, a classification submitted with a download form/API request, saving a getting started guide, or submitting a download with a guide URL qualifies. Unknown keys are preserved.
4. **The index must be rebuildable** from the filesystem alone. Do not store state only in the DB.
5. **No private data in the repo.** No real hostnames, IPs, tokens, share names or personal paths. `.env` stays in `.gitignore`.
6. **One download worker.** No parallel download logic beyond what aria2 does itself.
7. **No root in the container.** Respect `PUID`/`PGID` (`gosu`). Sanitize every path built from user input and reject path traversal.
8. **Tests without network.**
9. **No UI build step.** Jinja2, HTMX and vanilla JS. No `location.reload`. Third-party JS is vendored under `app/static/vendor/` with version and license; no CDN.
10. **SQLite stays on a local volume**, never on NFS.
11. **`8x` groups are never games.** `82_System_Software` holds OS/firmware/AI/utility software; `83_Tools_PC_Games` holds tools and utilities for modern Windows 10+ PC games; `85_PC_Mods` holds PC game mods and mod collections with `platform: Windows`; `86_3D_Print` holds retro-hardware 3D-print projects with `kind: model`. It never means retro `DOS_WIN`/Windows 95/98/DOS content, which stays in the retro game/collection groups; 83, 85 and 86 entries live directly under the group without a platform folder.
12. **Personal PC savegames live in `84_PC_Savegames`.** Separate entries go under `84_PC_Savegames/Windows/<entry>` with `kind: savegame`; keep one representation per save entry and keep savegames separate from games, tools, software and media.
13. **Retro manuals, hardware/software documentation and platform-specific technical/reference books live in `54_Documentation`.** Entries go under `54_Documentation/<platform>/<entry>` with the subject platform (or `General`) and `kind: book` or `kind: documentation`; retro non-fiction books and retro magazines live in `56_Retro_Literature`; novels and other fiction live in `57_Novels`; general non-retro non-fiction books/documentation stay out of scope.
14. **Photos of retro fairs and community meetups live in `92_Event_Photos`.** Entries go under `92_Event_Photos/Fairs/<entry>` or `92_Event_Photos/Meetups/<entry>` with `kind: photos`; keep private retro photo collections and general non-event photos out of the archive.
15. **Locations are `local` and optional `cloud`, merged into one catalog.** Both roots share one filesystem and one container mount (two bind mounts cause `EXDEV`). Schema keys entries by `(location, path)`; entry moves between roots are atomic, never overwrite, and update the index; inbound/download location defaults to `local`; conflicts are shown, not resolved silently. The USB mirror defaults to `-Overlay all` and offers `local`/`cloud` plus `-CloudSource`; it includes root `_logos` and `_tools` with cloud precedence while `_inbound` stays local-only.
16. **Device installations live in `12_Device_Installations`, separate from `11_Device_Images`.** Entries go under `12_Device_Installations/<target_device>/<entry>` with `kind: device_installation`, a required explicit `target_device` (e.g. `macOS`) and `platform` naming the emulated system; keep emulator/tool installations with their games separate from disk images.
17. **3D-print files for retro hardware live in `86_3D_Print`.** Entries go directly under `86_3D_Print/<entry>` with `kind: model`; `platform` names the target system (e.g. `MiSTer`) as metadata without a platform folder, and platform edits do not move these entries.
18. **Retro cheats live in `55_Cheats`.** Entries go under `55_Cheats/<platform>/<entry>` with the subject platform (or `General` for cross-platform works) and existing kinds such as `documentation`, `collection` or `other`; modern PC cheat tables stay in `83_Tools_PC_Games/Cheat_Tables`.
19. **Retro non-fiction books and retro magazines live in `56_Retro_Literature`.** Entries go under `56_Retro_Literature/<platform>/<entry>` with the subject platform (or `General` for cross-platform works) and `kind: book` or `kind: magazine`.
20. **Novels and other fiction live in `57_Novels`.** Entries go under `57_Novels/<platform>/<entry>` with the subject platform (or `General`) and `kind: book`.
21. **Retro toy collections live in `93_Retro_Toys`.** Entries go directly under `93_Retro_Toys/<entry>` with `kind: collection` and `platform` naming the toy brand or topic (for example `Tomy`, `Playmobil` or `Masters of the Universe`) as metadata without a platform folder; platform edits do not move these entries.
22. **Curated retro media lives in `91_media` with `Music`, `Video`, `Pictures` or `Podcasts`.** Entries go under `91_media/<media type>/<entry>`; `Pictures` holds game screenshots and picture collections (`kind: photos`), including explicitly archived modern PC game screenshots; `Podcasts` holds curated podcasts and radio features about retro computing, gaming and related nerd/digital culture (`kind: podcast`); general films, series, concerts and other non-game non-podcast media stay out of scope, while curated retro TV series fan collections live in `94_Retro_Series`.
23. **Standalone handheld and robot device packs live in `13_Device_Packs`.** Entries go under `13_Device_Packs/<platform>/<entry>` with `platform` naming the device family (for example `AiBO`, `Ambernic_RG35XX`, `Pocket_GO` or `Odroid_GO`) and explicit `target_device` metadata; firmware/software/SD-card/memory-stick packs use `kind: device_pack`, while accompanying cards or manuals may use `collection` or `documentation`; computer-, FPGA- and software images stay in `11_Device_Images`.
24. **Retro platform tools and utilities live in `58_Tools`.** Entries go under `58_Tools/<platform>/<entry>` with the target platform and `kind: tool`; modern Windows 10+ PC game tools stay in `83_Tools_PC_Games`.
25. **Retro platform source code projects live in `59_Sourcecode`.** Entries go under `59_Sourcecode/<platform>/<entry>` with the target platform and `kind: other` unless a more specific non-game kind applies.
26. **Retro TV series fan collections live in `94_Retro_Series`.** Entries go directly under `94_Retro_Series/<entry>` with `kind: collection` and `platform` naming the series or topic (for example `The Tripods`) as metadata without a platform folder; platform edits do not move these entries.

## Code conventions

- Python 3.12, `from __future__ import annotations`.
- Ruff: `line-length = 110`, rules `E, F, W, I`, target `py312`.
- A docstring in every module (first line), English names and log messages.
- Logging via `logging.getLogger(__name__)`.
- DB access always via `with session_scope() as s:` (plain `sqlite3`, no ORM).
- Scanner and path helpers ignore names starting with `_` or `.` and `@eaDir`.
- Timestamps are UTC, ISO strings with `Z` in API responses.
- Do not let runtime exceptions escape where availability matters (healthchecks, scanner): catch and log.
- No new dependencies without need. Runtime in `requirements.txt`, dev tools in `requirements-dev.txt`.

## CI/CD

- After every phase: commit in small steps and `git push` to `origin`.
- `.github/workflows/test.yml`: `ruff check .` and `pytest -q` on Python 3.12.
- `.github/workflows/build.yml`: runs tests, builds `linux/amd64`, pushes to GHCR, and optionally notifies a Watchtower webhook via repository secrets `WEBHOOK_URL`/`WEBHOOK_TOKEN` (logs only HTTP status, `updated` and `failed`; fails on non-200 or `failed > 0`, warns on `updated = 0`).
- `renovate.json`: weekly updates, minor/patch automerge.
- After every change run `ruff check .` and `pytest -q` before reporting it as done.

## Documentation map

| File | Purpose | Put here | Never here |
|---|---|---|---|
| `SPEC.md` | Normative behavior: taxonomy, `meta.yaml`, API, ENV, workflows | every behavior change plus changelog entry | how-to, rationale, status |
| `README.md` | Users and operators: quick start, configuration, volumes, USB mirror | how-to, ENV table, deployment | internal decisions, TODOs |
| `AGENTS.md` | Rules and orientation for work on the code | what must hold before the first change | status, changelog, user guide |
| `PLAN.md` | Status, phases, decision log (append-only), open points | new decisions and open points | behavior, how-to |
| `SCREENSHOTS.md` | Screenshot gallery, fictional demo data notes, regeneration steps | screenshot details and how to regenerate images | app behavior, user deployment guide |

Not in the repo: personal migration logs, real paths, share names or titles from the owner's data.

## License

MIT. Full text in `LICENSE`.
