# KhDiamond Premium vNext — Handoff Package

Personal, local-first **Movie, TV Series, and Anime Metadata Discovery & Multi-Account Download Manager**.

> **Scope:** This is a personal download-management application, **not** a streaming platform, video player, or public media host. It only manages authorized accounts and supported public/authorized endpoints. It does not bypass authentication, entitlements, access controls, or DRM.

**Handoff date:** 2026-12-24
**Original source (preserved):** `~/projects/khdiamon-project-full` (on this device: `/data/data/com.termux/files/home/projects/khdiamon-project-full`)
**Portable handoff copy:** `/storage/emulated/0/khdiamon-project-full`
**Application version:** `0.2.0` (package metadata in `pyproject.toml`; historical `CHANGELOG.md` uses an older `1.0.0-vnext` heading)

## At a Glance

- **Single modular monolith (`CoreEngine`)** shared by CLI (`kh`), FastAPI backend (`/api/v1`), and React + TypeScript + Vite dashboard (`frontend/`).
- **Persistence:** SQLite database `data/khdiamond.db` (20 tables, checksum-verified migrations `0001`–`0004`), AES-256-GCM encrypted vault `data/vault.json` with master key `data/.vault_master.key`, local media library `KhDiamond_Library/`.
- **Current data snapshot (verified with SQLite integrity check on a consistent backup):** 203 catalog items (130 `MOVIE`, 73 `TV_SERIES`), 0 episodes, 16 accounts (all `valid`, enabled), 6 blocked-account entries, 2 completed download jobs, 2 verified media files (2,624,546,364 bytes total), 5 catalog scans. Integrity `ok`; no foreign-key violations; applied migrations `0001`–`0004`; no pending migrations.
- **Live source processes (running at handoff time):** backend `http://127.0.0.1:8791`, frontend preview `http://127.0.0.1:4173`. Both are served from the original source tree, not from the portable copy.
- **Auth token:** already exists at `~/.config/khdiamond/api.token`. It is outside the project and is **not** included in this copy. **Never generate, replace, or print it.** See [Setup & Deployment](docs/SETUP_AND_DEPLOYMENT.md).
- **Two verified defects you must know about (details in [Known Issues](docs/KNOWN_ISSUES.md)):**
  1. Both completed `.mp4` files are actually **MPEG-TS** streams (`ffprobe` reports `format_name=mpegts`) because FFmpeg failed on the `.mp4.part` temporary suffix and the downloader fell back to raw segment concatenation. Browser playback requires a remux (copy codecs) and a fix to the FFmpeg call.
  2. Enqueuing jobs does not start the download worker. The worker must be started manually on the Queue page or with `POST /api/v1/queue/run`; API startup does not auto-recover interrupted jobs.
- **Watch/download feature status:** planned only. There is no media playback, streaming, Range-file, or direct-download endpoint yet.

## Documentation Map

Start with [CLAUDE.md](CLAUDE.md) for operating instructions and guardrails, then read the handoff documents:

| Document | Purpose |
| --- | --- |
| [CLAUDE.md](CLAUDE.md) | Instructions, guardrails, commands, and map for the next agent |
| [PROJECT_STATUS.md](docs/PROJECT_STATUS.md) | Verified current state, fixes kept, and what is not implemented |
| [DEVELOPMENT_PLAN.md](docs/DEVELOPMENT_PLAN.md) | Prioritized next work (remux repair, worker lifecycle, watch/download) |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Backend, frontend, data, auth, and process architecture |
| [API_REFERENCE.md](docs/API_REFERENCE.md) | Every implemented HTTP endpoint traced from source/runtime OpenAPI |
| [DATA_MODEL.md](docs/DATA_MODEL.md) | Schema, migrations, vault, data files, row counts, sensitivity |
| [PROJECT_FLOW.md](docs/PROJECT_FLOW.md) | End-to-end user, API, download, and failure flows |
| [SETUP_AND_DEPLOYMENT.md](docs/SETUP_AND_DEPLOYMENT.md) | Clean rebuild, run, backup/restore, portability, environment variables |
| [TESTING.md](docs/TESTING.md) | Test commands, coverage scope, and verification record |
| [KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md) | Confirmed bugs, limitations, stale docs, and portability caveats |
| [HANDOFF_TO_CLAUDE.md](docs/HANDOFF_TO_CLAUDE.md) | Copy contents, preservation record, verification, and first steps |

### Legacy documents (preserved, partly stale)

These files existed before the handoff and are retained unchanged. They describe earlier milestones and should not be treated as the current source of truth where they conflict with the documents above:

- [docs/API_CONTRACT.md](docs/API_CONTRACT.md)
- [docs/API_INDEPENDENT_CORE_TESTS.md](docs/API_INDEPENDENT_CORE_TESTS.md)
- [docs/CORE_ENGINE_ARCHITECTURE.md](docs/CORE_ENGINE_ARCHITECTURE.md)
- [docs/DATABASE_SCHEMA.md](docs/DATABASE_SCHEMA.md)
- [docs/MIGRATION_GUIDE.md](docs/MIGRATION_GUIDE.md)
- [docs/OPERATIONS.md](docs/OPERATIONS.md)
- [docs/README.md](docs/README.md)
- [docs/audit_report.html](docs/audit_report.html) (historical test run: 210 passed)
- [docs/security.md](docs/security.md)
- [CHANGELOG.md](CHANGELOG.md), [VERIFICATION.md](VERIFICATION.md)

## Quick Start (Original Source Environment)

The source environment is already installed and running. Never print or regenerate the token.

```bash
# Backend (uses existing token without echoing it)
cd ~/projects/khdiamon-project-full
export KHDIAMOND_API_TOKEN="$(tr -d '\r\n' < ~/.config/khdiamond/api.token)"
.venv/bin/kh api serve --host 127.0.0.1 --port 8791

# Frontend preview (separate terminal)
cd ~/projects/khdiamon-project-full/frontend
npm run preview -- --host 127.0.0.1 --port 4173 --strictPort
```

Open `http://127.0.0.1:4173` and paste the token from `~/.config/khdiamond/api.token` into Setup/Settings. The frontend defaults its API base URL to `http://127.0.0.1:8791`.

Alternatively, serve the built SPA directly from the API on one port:

```bash
cd ~/projects/khdiamon-project-full
export KHDIAMOND_API_TOKEN="$(tr -d '\r\n' < ~/.config/khdiamond/api.token)"
.venv/bin/kh api serve --host 127.0.0.1 --port 8790 --serve-frontend
```

Then set the API base URL in the UI to `http://127.0.0.1:8790`.

The portable copy at `/storage/emulated/0/khdiamon-project-full` excludes `.venv`, `frontend/node_modules`, caches, and temporary state. Rebuild those first; see [SETUP_AND_DEPLOYMENT.md](docs/SETUP_AND_DEPLOYMENT.md).

## Core CLI Commands

```text
kh status | kh diag | kh accounts ...
kh db status | kh db migrate | kh db backup -o <file> | kh db import-legacy-queue
kh scan movies --max-pages 50 | kh scan tvshows --max-pages 10
kh metadata fetch <khdiamond-url> | kh metadata show <id-or-slug>
kh enroll <email> | kh sync [email-or-id] | kh vault status
kh plan --all-movies --missing-only --enqueue
kh queue list | kh queue run [--once] | kh queue recover | kh queue pause/resume/cancel <id>
kh library list | kh library reconcile [--checksums]
kh api serve --host 127.0.0.1 --port 8790 [--serve-frontend]
```

## Safety Rules

1. **Token:** use the existing token at `~/.config/khdiamond/api.token`. Do not generate, rotate, replace, log, or copy its value into documentation, code, or this package.
2. **Data:** do not reset or recreate `data/khdiamond.db`, `data/vault.json`, or `data/.vault_master.key`; do not fabricate catalog, account, job, or file records.
3. **Backups:** copy live SQLite databases with an online backup/snapshot (`sqlite3` backup API or `kh db backup`), not by mixing raw database and WAL files.
4. **Secrets:** `data/.vault_master.key`, `data/vault.json`, `config.ini`, and `.accounts/accounts.json` are included because they are required for this handoff, but their contents must never be printed or published.
5. **Git:** the project is not a Git repository. Do not initialize or publish/push it without explicit user instruction.
6. **Original source:** keep `~/projects/khdiamon-project-full` untouched while working from the portable copy unless the user directs otherwise.
