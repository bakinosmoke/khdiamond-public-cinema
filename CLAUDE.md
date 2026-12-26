# CLAUDE.md — Operating Instructions for KhDiamond Premium vNext

This file is the entry point for Claude (or any coding agent) picking up this project. Read it completely before changing files or running destructive commands.

## 1. What This Project Is

KhDiamond Premium vNext is a local-first metadata discovery and multi-account media download manager for `khdiamond.net`. It has three interfaces over one modular-monolith core (`CoreEngine`):

- Python CLI: `kh` (`src/khdiamon/cli/main.py`, `src/khdiamon/interfaces/cli/core_commands.py`)
- FastAPI backend: `src/khdiamon/interfaces/api/` (default bind `127.0.0.1:8791` in the current live setup; CLI default port is `8790`)
- React + TypeScript dashboard: `frontend/` (built `frontend/dist/`, preview at `127.0.0.1:4173`)

It is **not** a streaming platform or video host. Playback/direct download in the web app is **not implemented** — only planned (see `docs/DEVELOPMENT_PLAN.md`).

## 2. Read Order

1. `README.md` — overview and document index
2. `docs/PROJECT_STATUS.md` — verified current state and defects
3. `docs/KNOWN_ISSUES.md` — confirmed bugs and portability traps
4. `docs/ARCHITECTURE.md` — code map and runtime model
5. `docs/API_REFERENCE.md` — exact implemented endpoints and JSON fields
6. `docs/DATA_MODEL.md` — schema, migrations, vault, and sensitive files
7. `docs/SETUP_AND_DEPLOYMENT.md` — rebuild/run/backup instructions
8. `docs/TESTING.md` — how verification was run and what it covers
9. `docs/DEVELOPMENT_PLAN.md` — prioritized next work
10. `docs/HANDOFF_TO_CLAUDE.md` — package contents and handoff verification

Legacy docs under `docs/` (e.g. `API_CONTRACT.md`, `DATABASE_SCHEMA.md`, `security.md`, `audit_report.html`, `VERIFICATION.md`) are partially stale. Do not trust them over the current files or source code.

## 3. Hard Guardrails

### Credentials and secrets

- The bearer token lives **outside** the project at `~/.config/khdiamond/api.token`.
- **Never** generate, rotate, replace, print, log, or embed the token value.
- To pass the token to the backend, read it from the file without echoing it:
  ```bash
  export KHDIAMOND_API_TOKEN="$(tr -d '\r\n' < ~/.config/khdiamond/api.token)"
  ```
- To call the API in scripts, read the token file in Python and never print it or request headers.
- Do not print or publish `data/.vault_master.key`, `data/vault.json`, `.accounts/accounts.json`, or `config.ini`.
- The backend falls back to the built-in development token `khdiamond-dev-token` only when no runtime/env token is configured. Always supply the real token via `KHDIAMOND_API_TOKEN` or the runtime; never rely on the fallback in normal operation.

### Data integrity

- `data/khdiamond.db` is live SQLite in WAL mode. Never copy it with a naive `cp` while the server is running.
- Use SQLite's online backup API (or `kh db backup -o ...`) for snapshots. Never copy a stale `-wal`/`-shm` alongside a replaced database.
- Never reset, delete, recreate, or fabricate rows in `data/khdiamond.db`.
- Never modify `KhDiamond_Library/` media files or metadata destructively.
- The existing source project `~/projects/khdiamon-project-full` must remain preserved. Work on the portable copy `/storage/emulated/0/khdiamon-project-full` unless the user explicitly says otherwise.
- Before replacing anything on shared storage, inspect and back up the existing destination. Keep timestamped backups.

### Version control and privacy

- The project is **not** a Git repository. Do not run `git init`, commit, publish, or push unless explicitly asked.
- Do not create `.env`/`.env.example` files; environment variables are documented in `docs/SETUP_AND_DEPLOYMENT.md`.
- Do not send project data or credentials to external services.

## 4. Current Runtime State (as of 2026-12-24)

- Live source backend: `http://127.0.0.1:8791` (was PID 23555 at handoff; PID is not permanent).
- Live source frontend preview: `http://127.0.0.1:4173` (was PID 23566).
- Backend health: `GET /health` → `{"status":"ok","service":"khdiamond-vnext","version":"0.2.0"}` (unauthenticated).
- `GET /` on the live backend returns a small JSON service descriptor because the live backend was started **without** `--serve-frontend`. The frontend preview serves `frontend/dist`.
- `GET /openapi.json` is available on the backend.
- The download worker is **not running automatically**. Jobs stay `queued` until someone starts the worker from the Queue page or calls `POST /api/v1/queue/run`.
- The existing destination before this handoff was an older partial copy (about 2.1 MB, empty library). It was preserved before replacement; see `docs/HANDOFF_TO_CLAUDE.md`.

## 5. Useful Commands

Run from the project root unless noted.

```bash
# Backend health / OpenAPI (no secrets)
curl -sS http://127.0.0.1:8791/health

# Run backend tests (offline suite, no network)
# Note: project .venv lacks pytest; this environment used pytest from a sibling venv:
PYTHONPATH="src:$HOME/linkx-venv/lib/python3.14/site-packages" PYTHONDONTWRITEBYTECODE=1 \
  .venv/bin/python -m pytest -q -p no:cacheprovider
# Expected current result: 254 passed, 1 warning

# Frontend type-check and production build
cd frontend && npx tsc --noEmit && npm run build

# Consistent DB snapshot and integrity check (read-only source)
python3 - <<'PY'
import sqlite3, tempfile, os
src = sqlite3.connect("data/khdiamond.db")
path = os.path.join(os.environ["TMPDIR"], "snapshot.db")
if os.path.exists(path): os.remove(path)
dst = sqlite3.connect(path)
src.backup(dst)
print(dst.execute("pragma integrity_check").fetchone())
print(dst.execute("pragma foreign_key_check").fetchall())
dst.close(); src.close()
PY

# Start backend from source with existing token (never prints token)
export KHDIAMOND_API_TOKEN="$(tr -d '\r\n' < ~/.config/khdiamond/api.token)"
.venv/bin/kh api serve --host 127.0.0.1 --port 8791

# Start frontend preview from source
cd frontend && npm run preview -- --host 127.0.0.1 --port 4173 --strictPort
```

If you need pytest inside the project venv, expose it via `PYTHONPATH` as above or install the `dev` optional dependencies (`pip install -e ".[dev]"`), which requires network/package availability. Do not modify `pyproject.toml` just to run tests.

## 6. Code Map

| Area | Path |
| --- | --- |
| App container / services wiring | `src/khdiamon/core/engine.py` |
| Domain models | `src/khdiamon/core/models/` |
| Services | `src/khdiamon/core/{catalog,metadata,accounts,queue,selection,library_files,downloader}/` |
| SQLite wrapper / migrations / repos / vault | `src/khdiamon/storage/` |
| Download engine (segment + FFmpeg concat) | `src/khdiamon/download.py` |
| Provider parsing | `src/khdiamon/providers/khdiamond/`, legacy `khdiamond_fetcher.py`, `catalog.py` |
| Network/login/HLS resolution | `src/khdiamon/network.py` |
| FastAPI app + auth + deps | `src/khdiamon/interfaces/api/{app.py,auth.py,deps.py}` |
| API route modules | `src/khdiamon/interfaces/api/routes/` (18 account routes, catalog, media, plan, queue, library, diagnostics, health) |
| CLI | `src/khdiamon/cli/`, `src/khdiamon/interfaces/cli/core_commands.py` |
| Diagnostics | `src/khdiamon/diagnostics/service.py` |
| Frontend app shell / routes | `frontend/src/App.tsx`, `main.tsx`, `components/Layout.tsx` |
| Frontend API + token/base URL | `frontend/src/api.ts`, `settings.ts` |
| Frontend pages | `frontend/src/pages/` (`Setup`, `Overview`, `Catalog`, `MediaDetail`, `Planner`, `Queue`, `Library`, `Accounts`, `Diagnostics`, `Settings`) |
| Tests | `tests/unit/`, `tests/integration/`, `tests/regression/`, `tests/fixtures/` |
| Build / helper scripts | `scripts/` (not part of runtime server) |

Detailed descriptions are in `docs/ARCHITECTURE.md` and `docs/PROJECT_FLOW.md`.

## 7. Confirmed Issues to Respect

Do not "fix" these accidentally or assume they do not exist:

1. **MPEG-TS in `.mp4`:** `download.py` writes FFmpeg output to `<dest>.mp4.part` without specifying `-f`, so FFmpeg fails with "Unable to choose an output format" and the code falls back to raw concatenation of `.ts` segments. Both completed library files are `format_name=mpegts`. Fix requires specifying output format/using a valid temporary extension, then remuxing the two existing files.
2. **Manual worker start only:** API lifespan does not auto-start `DownloadWorker`, and it does not call `recover_on_startup()`. Only the Queue page "Start worker" button / `POST /api/v1/queue/run` starts processing; `kh queue recover` is a separate manual CLI action.
3. **Absolute paths in DB:** `media_files.file_path` and `download_jobs.target_path` store absolute paths under the original source root. After moving to another location, `kh library reconcile` would mark them missing until paths are migrated or library files are restored at the same absolute path.
4. **No watch/download endpoint:** Library lists metadata only. No `/stream`, `/media-file`, or Range download route exists.
5. **Public movie scans return 0 items:** all 5 recorded scans have `public_movies` discovered=0 while `public_tvshows` discovers 73; the 130 movie records came from account-library sync (`in_account_library`) and have no posters/genres/movie details/people/source_records.
6. **Stale legacy docs:** older docs claim 210 tests, 0001–0003 migrations, and "no encrypted vault implemented"; those are historical. Current migrations are 0001–0004 and `EncryptedVault` exists and is used. Root `README.md` once linked `docs/SECURITY.md` (uppercase) while the file is `docs/security.md`.
7. **CORS/origin:** default CORS allowlist is localhost/127.0.0.1 ports 5173, 4173, 8790, 8000. Opening the preview from a LAN IP requires setting `KHDIAMOND_CORS_ORIGINS`; the server binds to `127.0.0.1` by default. Do not expose the token over a LAN without TLS/auth protection.
8. **Storage permissions:** copying to `/storage/emulated/0` changes POSIX ownership/mode semantics (FUSE/shared storage). The vault files are still sensitive; do not loosen access or publish the folder.

Full details and evidence are in `docs/KNOWN_ISSUES.md`.

## 8. Conventions for Changes

- Keep the modular monolith: HTTP concerns stay in `interfaces/api/`, business logic in `core/`, persistence in `storage/`. Do not create a second downloader or a second database.
- Keep endpoints under `/api/v1`; protect new routes with `Depends(require_auth)`; keep `/health` unauthenticated.
- Never add secret columns to SQLite; credentials and cookies belong in `EncryptedVault` only.
- Preserve existing user data and fail closed on auth/entitlement errors. Do not fabricate access mappings or file verification.
- Frontend: API types live in `frontend/src/types.ts`, fetch wrappers in `api.ts`, token/base URL persistence plus normalization in `settings.ts`. Keep 401 handling routed through `AUTH_ERROR_EVENT` so the app returns to Setup with the real backend error.
- Rebuild `frontend/dist` after frontend changes (`npm run build`) and verify `dist/index.html` is the clean 500-byte Vite output (no injected diagnostic scripts).
- Tests are offline by design (`tests/conftest.py` stubs `curl_cffi`). Never add tests that hit the live site or require real credentials.
- Any new feature must update the relevant `docs/` file and keep `docs/API_REFERENCE.md` synchronized with actual route code.

## 9. First Actions for the Next Agent

1. Verify the live token and backend without printing the token: `curl /health`, then authenticate a harmless `GET /api/v1/catalog/stats` using a script that reads the token file.
2. Confirm `data/` and `KhDiamond_Library/` on the portable copy are intact (see `docs/HANDOFF_TO_CLAUDE.md`).
3. Before feature work, implement the P0 items in `docs/DEVELOPMENT_PLAN.md`: FFmpeg output format fix + remux of the two existing movies, and explicit worker lifecycle (auto-start/recovery policy).
4. Only then build the watch/download feature (Range streaming + direct download + UI), verifying with real `ffprobe` playback compatibility and Range requests.
5. Back up the database consistently before any migration or repair.
