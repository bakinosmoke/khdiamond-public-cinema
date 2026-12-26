# Architecture

## High-Level Shape

KhDiamond Premium vNext is a **single modular monolith**. One process-local `CoreEngine` owns configuration-independent domain services, repositories, the SQLite database, the encrypted vault, and the download worker. Three interfaces sit on top:

```
Browser (React + Vite, http://127.0.0.1:4173)
        │  fetch JSON / SSE, Authorization: Bearer <token>
        ▼
FastAPI app (src/khdiamon/interfaces/api, http://127.0.0.1:8791)
        │  Depends(get_engine) → CoreEngine
        ▼
CoreEngine (src/khdiamon/core/engine.py)
 ├─ Repositories (src/khdiamon/storage/repositories) ── SQLite data/khdiamond.db (WAL)
 ├─ EncryptedVault (data/vault.json + data/.vault_master.key) ── AES-256-GCM / Scrypt
 ├─ SessionPool + CredentialResolver ── network login / cookie cache
 ├─ Services (metadata, catalog, accounts, access, selection, planner, queue, library, library sync, diagnostics)
 └─ DownloadWorker ── resolve_episode() + download_episode() (segments + FFmpeg concat)
        ▲
CLI (`kh`, src/khdiamon/cli + interfaces/cli/core_commands.py)
```

There is no web framework import inside `core/` services; HTTP concerns (Pydantic request bodies, status codes, CORS, SPA fallback, SSE) live under `interfaces/api/`.

## Backend Layers

### Bootstrap and configuration

- `src/khdiamon/__init__.py` resolves `BASE_DIR`:
  - `KHDIAMON_HOME` env override if set;
  - otherwise the checkout root when `pyproject.toml` exists beside `src/`;
  - installed wheels fall back to the platform user data directory.
  `__version__` comes from package metadata (`0.2.0`, fallback same string).
- `src/khdiamon/config.py` loads `BASE_DIR/config.ini`. Missing config is populated from shipped defaults; corrupt files are backed up and left untouched. Sections: `general`, `network`, `behaviour`, `ffmpeg`, `accounts`. The legacy `[telegram]` section is deliberately dropped.
- `scripts/` and root `main.py` / `khdiamond_fetcher.py` are compatibility/helper entry points, not required for the API process.

### Persistence and security

- `Database` (`src/khdiamon/storage/database.py`): thread-safe (re-entrant lock) `sqlite3` wrapper, explicit transactions/savepoints, WAL-friendly, FK enforcement, `integrity_check`, `backup_to()` using SQLite online backup API.
- `storage/migrations.py`: checksum-verified migration runner. Four migrations are defined (`0001`–`0004`), covering 20 application tables plus `schema_migrations`. Applied migration checksums are verified against source; modified historical migrations are rejected. See [DATA_MODEL.md](DATA_MODEL.md).
- Repositories (`storage/repositories/`): `MediaRepository`, `CatalogScanRepository`, `AccountRepository`, `DownloadJobRepository`, `MediaFileRepository`, `SettingsRepository`. They scrub error text and never store secrets.
- `EncryptedVault` (`storage/vault.py`): AES-256-GCM entries with Scrypt-derived key material, atomic writes, owner-only permissions on POSIX; master key file `data/.vault_master.key` or passphrase option. Passwords and session cookies live only here (and transiently in memory); SQLite holds opaque `vault_ref`/`vault_key_ref` and masked identifiers.

### Domain services (`src/khdiamon/core/`)

`CoreEngine` constructs, in order:

| Component | Responsibility |
| --- | --- |
| `MediaService` (`core/metadata/service.py`) | Canonical media queries, detail bundles (`media`, `movie`, `series`, `seasons`, `episodes`, `artwork`, `directors`, `cast`, `genres`, `source_records`), counts, genres |
| `MetadataService` | URL fetch/ingest via KhDiamond provider, persistence in SQLite |
| `CatalogService` (`core/catalog/service.py`) | Public `/movies/` and `/tvshows/` scans with checkpointed `catalog_scans`; series ingest stores titles/posters/source records; movie ingest stores metadata |
| `AccountService` (`core/accounts/service.py`) | Enroll/import accounts, credentials to vault, enable/disable/delete (delete adds to `blocked_accounts` denylist), status counters, session metadata |
| `AccessMappingService` | Records `account_media_access` states (`in_library`, `confirmed`, `denied`, etc.); chooses eligible enabled+authorized+healthy account with observed access only |
| `SelectionService` (`core/selection/service.py`) | Resolves movie/series criteria (episode IDs, `SxxExx-SyyEzz` range, season, grouping, missing/confirmed filters) to `SelectionTarget`s |
| `DownloadPlanner` (`core/selection/planner.py`) | Builds pre-queue `DownloadPlan` with dispositions `ready`, `already_downloaded`, `duplicate_job`, `unavailable`, `needs_reauth`; bulk threshold 10 |
| `LibraryService` (`core/library_files/service.py`) | Deterministic target paths, SHA-256 verification + FFprobe metadata registration, disk reconciliation (`verified`/`missing`/`corrupt`), stats |
| `DownloadQueueService` (`core/queue/service.py`) | Durable job state machine, dedupe active duplicates, attempts/events, error-class transitions, completion only after verified file registration |
| `LibrarySyncService` (`core/accounts/library_sync.py`) | Fetches account library entries, creates placeholder media items (`in_account_library`) and `in_library` access mappings |
| `DiagnosticsService` (`diagnostics/service.py`) | Sanitized health report: DB integrity, migrations, secret-column audit, tool versions, disk, queue/account/file counts |

### Downloader

- `DownloadWorker` (`core/downloader/worker.py`) is a thin orchestrator:
  1. Promotes due `retry_wait` jobs to `queued`.
  2. Claims the highest-priority queued job via `start_attempt()` (sets `downloading`, creates attempt/event).
  3. Resolves the media page through `khdiamon.network.resolve_episode()` using `SessionPool.get_session()`; classifies `AuthenticationError` → `SESSION_EXPIRED` → `needs_reauth`, `EntitlementDeniedError` → `ENTITLEMENT_DENIED` → `unavailable` (and records denied access), `UnsupportedPlaylistError` → `unsupported_media` → `unavailable`, missing filesystem space → `paused`.
  4. Downloads HLS segments with `khdiamon.download.download_episode()`: shared async session, bounded concurrency/retries, per-segment resume manifest validated by SHA-256, cancellation checks, temporary output, then FFmpeg concat attempt.
  5. On success calls `queue.mark_completed()`, which verifies the real file (non-empty, SHA-256, optional FFprobe) and registers `media_files` as `verified`.
- `WorkerConfig` defaults: `parallel=8`, `retries=4`, `timeout=60`, `use_ffmpeg_concat=True`, `keep_segments=False`, `min_free_mb=100`, `concurrency=1` (processing is sequential).
- **Lifecycle gap:** `POST /api/v1/queue/run` calls `worker.start()`, which spawns a daemon thread (`khd-download-worker`). API lifespan does not start or recover the worker; `deps.ApiRuntime` has unused `worker`/`worker_thread` fields and `shutdown_runtime()` stops one if attached. `kh queue recover` calls `queue.recover_on_startup()` manually. Enqueue endpoints only insert `queued` rows.
- **FFmpeg defect:** `download_episode()` passes `tmp_dest = <dest>.mp4.part` to `ffmpeg -i concat.txt -c copy <tmp_dest>` without `-f`. FFmpeg cannot infer the muxer and exits; the broad `except Exception` logs a warning and falls back to raw concatenation of MPEG-TS segments into `.mp4`. See [KNOWN_ISSUES.md](KNOWN_ISSUES.md).

### HTTP layer (`src/khdiamon/interfaces/api/`)

- `app.py` `create_app(...)`: builds or accepts a `CoreEngine`; resolves DB, library root, vault, token; initializes runtime in lifespan; registers CORS; mounts unauthenticated health router twice (`/health`, `/api/v1/health`); mounts all other routers under `/api/v1` with `Depends(require_auth)`; optionally serves built SPA when `frontend_dist/index.html` exists.
  - Default live bind/port is chosen by CLI (`kh api serve` defaults `127.0.0.1:8790`; the running source services use 8791 for API and 4173 for Vite preview).
  - Default DB: `<BASE_DIR>/data/khdiamond.db`; default library: `<BASE_DIR>/KhDiamond_Library`; vault: `<db parent>/vault.json` if db path is custom/env, else `<BASE_DIR>/data/vault.json`.
  - Environment fallbacks: `KHDIAMOND_DB_PATH`/`KHDIAMON_DB_PATH`; `KHDIAMOND_LIBRARY_ROOT`/`KHDIAMOND_DOWNLOAD_ROOT`/`KHDIAMON_LIBRARY_ROOT`; token envs below.
- `auth.py`: `get_configured_token()` priority: runtime token supplied to `create_app`/env resolution → `KHDIAMOND_API_TOKEN` → `KHDIAMON_API_TOKEN` → `KHD_API_TOKEN` → built-in dev default `khdiamond-dev-token`. `require_bearer_token` reads `Authorization: Bearer <token>`, compares with `hmac.compare_digest`, returns 401 `Missing bearer token` or `Invalid API token` with `WWW-Authenticate: Bearer`.
- `deps.py`: process-global `ApiRuntime` (`engine`, `token`, `owns_engine`, optional `worker`/`worker_thread`); `get_engine()` dependency; `shutdown_runtime()` stops attached worker and closes owned engine.
- CORS: default origins `http://127.0.0.1:5173`, `http://localhost:5173`, `http://127.0.0.1:4173`, `http://localhost:4173`, `http://127.0.0.1:8790`, `http://localhost:8790`, `http://127.0.0.1:8000`, `http://localhost:8000`; override with comma-separated `KHDIAMOND_CORS_ORIGINS`. `allow_credentials=False`, all methods/headers.
- SPA mode (`--serve-frontend`): mounts `frontend/dist/assets` and serves `index.html` for `/` and non-API paths via catch-all; rejects paths resolving outside `dist` and returns 404 for `api/*` and `health`. Without `--serve-frontend`, `GET /` returns `{service, version, health, api_prefix}` and appears in OpenAPI.
- Routes live in `interfaces/api/routes/` (`accounts.py`, `catalog.py`, `diagnostics.py`, `health.py`, `library.py`, `media.py`, `plan.py`, `queue.py`). Exact endpoints and fields are in [API_REFERENCE.md](API_REFERENCE.md).

### CLI

- Entry point `kh = khdiamon.cli.main:main` (`pyproject.toml`), also root `main.py`.
- `kh api serve` supports `--host`, `--port`, `--db`, `--library`, `--token`, `--serve-frontend`, `--reload` (factory mode). In non-reload mode it calls `create_app(...)` directly with `frontend_dist` set only when `--serve-frontend` and `BASE_DIR/frontend/dist/index.html` exist.
- Core commands in `interfaces/cli/core_commands.py`: `db` (`status`, `migrate`, `backup`, `import-legacy-queue`), `catalog` (`list`, `stats`, `scans`, `scan`), `metadata` (`fetch`, `show`, `self-test`), `accounts`/`enroll`/`sync`/`vault`, `plan`, `queue` (`list`, `run [--once]`, `recover`, `pause`, `resume`, `cancel`), `library` (`list`, `reconcile`), `diag`, legacy top-level commands.

## Frontend Architecture (`frontend/`)

- Stack: React 18, TypeScript 5.6, react-router-dom 6, lucide-react icons, Vite 6. Build output `frontend/dist/` (clean `index.html` + hashed `/assets/*`).
- Entry `src/main.tsx` → `BrowserRouter` → `App`.
- `App.tsx` gates on `hasToken()`:
  - No token → `Setup` (initial error from global auth event if any).
  - Token → `Layout` (sidebar + mobile toggle/topbar) with routes `/` Overview, `/catalog`, `/media/:id`, `/accounts`, `/plan` (Planner), `/queue`, `/library`, `/diagnostics`, `/settings`, `*` NotFound.
  - Listens for `khdiamond:auth-error`: clears token, shows Setup with the real backend 401 message plus token-file hint.
- `settings.ts`: localStorage keys `khdiamond.baseUrl` and `khdiamond.token` with in-memory fallback if storage is blocked; default base URL `http://127.0.0.1:8791`; `normalizeToken()` strips BOM/zero-width chars, trims, removes line breaks/whitespace, strips pasted `Authorization:` / `Bearer` prefixes and wrapping quotes; trailing slashes removed from base URL.
- `api.ts`: fetch wrapper accepts `{baseUrl, token, notifyAuthError}` config. Builds JSON headers, attaches `Authorization: Bearer` for every path except `/health*`, maps network failures to `ApiError(status=0)` (`Cannot reach backend at ...`), parses `{detail}` or `{message}` error bodies, emits `AUTH_ERROR_EVENT` on 401 for non-health requests when enabled, handles 204. `checkConnection()` calls `/health` then `/api/v1/catalog/stats` with an explicit token/base URL and `notifyAuthError:false`, so Setup/Settings validate before saving.
- Hooks/UI: `hooks/useApi.ts` generic load/cancel/error hook; `components/ui.tsx` (`Alert`, `Badge`, `StatusBadge`, `Spinner`, `LoadingState`, `EmptyState`, `ErrorState`, `Rating`); `components/PlanView.tsx` renders plans and enqueues; `components/Layout.tsx` navigation; `styles.css` responsive layout.
- Pages: `Overview` loads stats/queue/library/diagnostics with error/retry; `Catalog` browses movies/series with search/year/type filters and triggers scans; `MediaDetail` shows metadata/files, builds plan, can refresh metadata; `Accounts` lists/manages/verifies/syncs accounts; `Planner` builds series/movie plans; `Queue` polls queue + runner status every 5 s and exposes Start worker / Pause / Resume / Cancel; `Library` lists verified files and reconciles; `Diagnostics` displays report and backup button; `Settings` edits connection.
- **Not present:** any video playback element, Watch button, or direct file-download link. Library rows show paths only.

## Process and Deployment Model

- Current source runtime uses two processes: uvicorn API on `127.0.0.1:8791` and Vite preview on `127.0.0.1:4173`. The browser calls the API cross-origin; the default CORS allowlist includes the preview origin.
- Single-process `CoreEngine`: SQLite connection protected by an in-process lock; no cross-process queue locking/recovery daemon. Run one API worker process per database.
- `--serve-frontend` offers single-origin hosting (for example port 8790); set the frontend API base URL to that origin in Setup/Settings.
- The portable copy at `/storage/emulated/0/khdiamon-project-full` is a cold package: `.venv` and `frontend/node_modules` are excluded; rebuild them before running. The live source services still serve the original tree.
- File paths stored in SQLite are absolute paths from the original source root; see portability notes in [KNOWN_ISSUES.md](KNOWN_ISSUES.md) and [HANDOFF_TO_CLAUDE.md](HANDOFF_TO_CLAUDE.md).
