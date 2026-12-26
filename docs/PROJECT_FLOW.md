# Project Flow

End-to-end behavior as implemented in source on 2026-12-24. For exact request/response fields see [API_REFERENCE.md](API_REFERENCE.md); for schema objects see [DATA_MODEL.md](DATA_MODEL.md).

## 1. Startup and Browser Connection

1. `kh api serve` (CLI default `127.0.0.1:8790`; live source uses `127.0.0.1:8791`) builds the FastAPI app and, on lifespan startup, creates `CoreEngine(db_path, library_root, vault_path)`. `CoreEngine` opens SQLite, runs checksum-verified migrations (`auto_migrate=True`), and constructs all services and a `DownloadWorker` instance (not started).
2. The backend exposes unauthenticated `GET /health`, `GET /api/v1/health`, `GET /`, and `GET /openapi.json`. Every other route is mounted under `/api/v1` with `Depends(require_auth)` (constant-time bearer-token check).
3. The frontend (`frontend/dist` via Vite preview or API `--serve-frontend`) loads `App.tsx`.
   - No token in `localStorage`/memory → **Setup** page.
   - Setup normalizes the pasted token (`normalizeToken()` in `frontend/src/settings.ts`) and calls `checkConnection(baseUrl, token)`: `GET /health` first, then authenticated `GET /api/v1/catalog/stats`. Settings are saved only after authentication succeeds.
   - A `401` displays the backend `detail` plus the token-file hint. No token is ever sent to `/health` or logged.
4. Once configured, the app renders `Layout` with routes: `/` Overview, `/catalog`, `/media/:id`, `/accounts`, `/plan`, `/queue`, `/library`, `/diagnostics`, `/settings`.
5. Any authenticated request returning `401` triggers `khdiamond:auth-error`; `App.tsx` clears the stored token and returns to Setup with the real backend error.

## 2. Catalog Population Flows

### Public catalog scans

- UI Catalog or `POST /api/v1/scan` (`scope=movies|tvshows`) or `kh scan movies|tvshows`.
- A scan row is created in `catalog_scans`; the service walks public listing pages with a fresh session and checkpoints pagination (`current_page`, `total_pages`, `next_cursor_url`).
- `tvshows` scan ingests series media items, `series_details`, artwork (poster) and `source_records`; current database has 73 series from 2 scans.
- `movies` scans currently discover 0 items in all 3 recorded scans (see [KNOWN_ISSUES.md](KNOWN_ISSUES.md)).
- Scan errors are recorded on the scan row (`status`, `error_summary`), not as HTTP 5xx, except request validation errors.

### Metadata fetch by URL

- UI Catalog URL field, MediaDetail "refresh metadata", `POST /api/v1/metadata/fetch`, or `kh metadata fetch <url>`.
- `MetadataService.fetch_and_ingest_url()` validates the KhDiamond URL, parses the page through `providers/khdiamond/` (movie, series, or standalone episode), and upserts media details, artwork, people, genres, seasons/episodes, and `source_records` in SQLite. Returns the detail bundle.
- No credentials are required for public metadata; no automated test contacts the live site.

### Account library sync

- UI Accounts (per account or "Sync all"), `POST /api/v1/accounts/{id}/sync`, `POST /api/v1/accounts/sync-all`, or `kh sync [email]`.
- `LibrarySyncService.sync_account()` gets an authenticated session from `SessionPool`, fetches the account's authorized library, creates/updates `media_items` placeholders with `availability_state=in_account_library`, and writes `account_media_access` rows with `access_state=in_library`.
- Current database: 130 movies and 209 access mappings came from account sync. These movies have titles/URLs/state but no detail rows, posters, genres, cast, or source records.

## 3. Account Lifecycle

- **Enroll** (`POST /api/v1/accounts`, `POST /api/v1/accounts/import`, CLI `kh enroll`): validates email/password, rejects permanently blocked email hashes (`blocked_accounts`), encrypts the password into `EncryptedVault` under the account's `vault_ref`, and stores only masked email, email hash, and vault reference in SQLite.
- **Verify** (`POST /api/v1/accounts/{id}/verify`, `/verify-all`): logs in/validates session through `SessionPool`; success marks `status=valid` and records an active session; failure invalidates cached session and marks `needs_reauth`. Disabled accounts report `disabled` without network work. (The top-level legacy CLI `kh verify` validates the legacy `AccountManager` active account in `accounts.txt`, not a vNext vault account.)
- **Disable/enable** (`PATCH`, `/enable`, `/disable`, `/bulk-status`): controls `enabled`; planner only assigns enabled, authorized, healthy accounts with observed access.
- **Update credentials** (`POST /api/v1/accounts/{id}/credentials`): requires new password, updates vault entry, invalidates cached session, sets `needs_reauth` with reason `credentials updated`. `PATCH` ignores `password`.
- **Delete** (`DELETE /api/v1/accounts/{id}`): adds email hash to `blocked_accounts` (reason = `last_error` or `"removed by operator"`), deletes the account row (cascades sessions/access), removes vault entry if present. `POST /api/v1/accounts/unblock` removes a denylist hash.
- **Sessions** (`GET`/`POST /api/v1/accounts/{id}/sessions`): returns or records latest session metadata only; cookies/passwords never appear in responses.

## 4. Selection, Planning, and Enqueue

1. **Build plan** (`POST /api/v1/plan`, UI Planner/MediaDetail): no queue or file mutations.
   - `mode=movies`: single `media_id` or all movies filtered by `confirmed_only`/`missing_only`.
   - `mode=series`: requires `series_id`; supports `season`, `range` (`S01E01-S01E12`), `grouping` (`SEASON`/`SPECIAL`/`OVA`), `episode_ids`, `missing_only`, `confirmed_only`. With `episodes=0` today, series selection returns no targets.
   - `DownloadPlanner.build_plan()` evaluates each target in order:
     1. Verified local file already exists for the quality → `already_downloaded`.
     2. Active duplicate job for same media/episode/quality → `duplicate_job`.
     3. No eligible account (`enabled`, `authorized`, healthy, access mapping for that media/episode) → `needs_reauth` if reauth required, else `unavailable`.
     4. Eligible account selected → `ready`, with deterministic target path under `library_root`.
   - `requires_bulk_confirmation` is true when `ready_count >= 10`.
2. **Enqueue** (`POST /api/v1/plan/enqueue` or Planner "Enqueue"): only `ready` items are considered.
   - If ready items ≥ 10 and `confirm_bulk` is false → HTTP 400. The frontend wrapper `enqueuePlan()` in `frontend/src/api.ts` always sends `confirm_bulk: true` (the UI displays the bulk notice but does not ask for a separate confirmation click); direct API/CLI callers must pass confirmation explicitly (`confirm_bulk=true` for API, `--confirm-bulk` for CLI).
   - Each item calls `DownloadQueueService.enqueue_item()`: deduplicates active jobs for `(media_item_id, episode_id, quality)`, inserts a `queued` job, records a `job_queued` event. Result `{created, skipped_duplicates}`.
   - **No worker starts automatically.** Jobs wait until the user clicks "Start worker" on the Queue page or calls `POST /api/v1/queue/run` (or CLI `kh queue run`).
   - CLI equivalent: `kh plan --all-movies --missing-only --enqueue [--confirm-bulk]`. Note the CLI opens the engine with `config.ini [general] output_dir` (currently `downloads`), while the API defaults its library root to `KhDiamond_Library`; see [KNOWN_ISSUES.md](KNOWN_ISSUES.md).

## 5. Download Worker Flow

1. **Start**: Queue page button, `POST /api/v1/queue/run` (optional `{"once": bool}`), or CLI `kh queue run [--once]`. API starts a daemon thread (`DownloadWorker.start()`); if already running it returns `started=false` with the active job id. CLI calls `run()` synchronously in the terminal.
2. **Loop** (`DownloadWorker.run()`):
   - Promote due `retry_wait` jobs (`next_retry_at <= now`) to `queued`.
   - Pick the `queued` job with highest `priority` then earliest `created_at`.
   - `start_attempt()` sets status `downloading`, increments `attempt_count`, creates a running `download_attempts` row and `attempt_started` event.
   - Re-check assigned account exists, is enabled and authorized; otherwise record `ENTITLEMENT_DENIED`.
   - Resolve playlist via `resolve_episode(session, source_url, quality=requested_quality, timeout, strict=True)` using a reusable authenticated session; fresh page/player resolution per job.
   - Determine destination: job `target_path` if set, else `build_library_path()` (`Movies/<title (year)>/<title (year)>.mp4` for movies; `Series/<title>/Season NN/...` for episodes).
   - Ensure destination directory and require at least `WorkerConfig.min_free_mb` (100 MB default) free.
   - Download segments asynchronously (`parallel=8`, `retries=4`, `timeout=60`), resuming per-segment downloads from `__state__` manifests validated by SHA-256, checking cancellation between segments; progress updates `segments_done`/`segments_total`/`progress_percent`.
   - Concatenate segments: intended path is FFmpeg concat (`-c copy`) to `<dest>.part`; **actual behavior** is that FFmpeg fails on the `.mp4.part` extension and the code falls back to raw concatenation of MPEG-TS segments into the `.mp4` file (see [KNOWN_ISSUES.md](KNOWN_ISSUES.md)).
   - On success `queue.mark_completed()` calls `LibraryService.verify_and_register()`: file must exist and be non-empty; computes SHA-256, optionally FFprobe dimensions/duration, and upserts a `verified` `media_files` row. Then sets job `completed`, fills `resolved_quality`, bytes, progress 100, `completed_at`, marks attempt `succeeded`, records `job_completed`. Jobs never complete without a registered real file.
3. **Failure classification** (`record_failure()`):
   - `AuthenticationError` → invalidate account session, account `needs_reauth`, job `SESSION_EXPIRED` → status `needs_reauth`.
   - `EntitlementDeniedError` → job `ENTITLEMENT_DENIED` → status `unavailable`; access mapping marked denied for the assigned account.
   - `UnsupportedPlaylistError` → `UNSUPPORTED_MEDIA` → status `unavailable`.
   - Disk-space errors → `DISK_SPACE` → status `paused`.
   - `DownloadCancelled` → if job is `paused`, attempt finished as cancelled and job stays `paused`; otherwise status `cancelled`.
   - `IncompleteDownloadError` → `NETWORK`, and resolver returning no source → `INVALID_RESPONSE`; both are transient.
   - Other unexpected exceptions are logged by type only and classified `NETWORK` transiently.
   - **Transient** classes (`network`, `timeout`, `rate_limit`, `invalid_response`) while `attempt_count < max_attempts` → status `retry_wait`, `next_retry_at = now + min(300, 15 * 2^(attempt-1))` seconds (15/30/60/120/240/300); once attempts are exhausted → `failed`.
4. **Stop/idle**: default loop ends when no `queued` job exists or cancellation event set; thread clears `running`/`active_job_id` in `finally`. `once=true` breaks after one processed job. There is no automatic restart, no API lifespan recovery, and no auto-start after enqueue; `kh queue recover` (calls `recover_on_startup()`) resets `downloading`/`processing`/`verifying` rows to `queued` with a `crash_recovery` event.

## 6. Pause, Resume, Cancel, and Events

- `POST /api/v1/queue/{id}/pause`: allowed only when status is in `ACTIVE_JOB_STATUSES` (`planned, queued, waiting, downloading, processing, verifying, retry_wait, paused`); sets `paused`, records `job_paused`. During an active download, `_JobCancelEvent` detects the DB status change between segments and aborts the transfer so the job stays paused.
- `POST /api/v1/queue/{id}/resume`: allowed from `paused`, `retry_wait`, or `needs_reauth`; sets `queued`, clears `next_retry_at` and `last_error`, records `job_resumed`. Does **not** start the worker.
- `POST /api/v1/queue/{id}/cancel`: allowed for any non-`completed`, non-`cancelled` status (including failed/unavailable); sets `cancelled`, `error_class=cancelled`, `last_error="cancelled by user"`, records `job_cancelled`.
- Queue page polls `GET /api/v1/queue` and `GET /api/v1/queue/run/status` every 5 seconds. `GET /api/v1/events` provides an SSE `queue_snapshot` stream (bearer auth; supports `once=true` and `interval`), not currently consumed by the React page.

## 7. Library, Diagnostics, Backup

- `GET /api/v1/library`: lists `media_files` records and stats (`total`, `verified`, `missing`, `corrupt`, `total_bytes`). Currently 2 verified movies, no playback or download actions in the UI or API.
- `POST /api/v1/library/reconcile` (`checksums` bool): for every DB file row, marks `missing` if path not a file, `corrupt` if size ≤ 0 or (when `checksums=true`) SHA-256 differs, otherwise sets `verified`. Does not modify files on disk. **Do not run from the portable copy until absolute paths are migrated**; current DB paths point into the original source root.
- `GET /api/v1/diagnostics`: non-secret report including DB integrity, applied/pending migrations, secret-column violations, ffmpeg/ffprobe availability, library root writability (writes/deletes `.khd_write_probe`), disk free, counts.
- `POST /api/v1/diagnostics/backup` or Diagnostics page button: `Database.backup_to()` creates a consistent online snapshot in `data/backups/khdiamond-<UTC timestamp>.db` via SQLite backup API.

## 8. Frontend Page Map

| Route | Page | Main actions |
| --- | --- | --- |
| Setup (pre-auth) | `Setup.tsx` | Enter base URL/token, test `/health` + authenticated stats, save |
| `/` | `Overview.tsx` | Loads stats, queue, library, diagnostics; error state with Retry |
| `/catalog` | `Catalog.tsx` | Search/filter/paginate catalog, start movie/tvshows scans, fetch metadata by URL |
| `/media/:id` | `MediaDetail.tsx` | View metadata/files, build plan, refresh metadata |
| `/accounts` | `Accounts.tsx` | Add/import accounts, verify, enable/disable, delete, sync one/all, view blocked |
| `/plan` | `Planner.tsx` | Build movie/series plan and render `PlanView` for enqueue |
| `/queue` | `Queue.tsx` | Poll queue/worker, start worker, pause/resume/cancel, job detail |
| `/library` | `Library.tsx` | View verified files, stats, reconcile (no watch/download) |
| `/diagnostics` | `Diagnostics.tsx` | View diagnostics report, create DB backup |
| `/settings` | `Settings.tsx` | Update connection settings after re-testing |

## 9. CLI Flow Differences

- `kh` dispatches legacy top-level commands (`status`, `accounts`, `verify`, `history`, `download`, `diag`) and vNext core subcommands (`db`, `catalog`, `metadata`, `plan`, `queue`, `scan`, `enroll`, `sync`, `vault`, `library`, `api serve`).
- Top-level legacy commands use the older 0.2.0 `AccountManager`/`History`/`queue.json` stack (`.accounts/`, `accounts.txt`, `history.db`, `khdiamond_fetcher.py` and legacy `catalog.py`/`queue.py`/`store.py`); they do not operate the vNext vault, SQLite queue, or FastAPI dashboard state. Prefer the core subcommands or HTTP API for vNext data.
- Core CLI commands open a `CoreEngine` directly against `data/khdiamond.db` and `data/vault.json`, with library root from `config.ini [general] output_dir` (currently `downloads`), whereas the API process defaults to `KhDiamond_Library`. `kh db migrate` creates a pre-migration snapshot under `data/backups/`; API startup auto-migration does not pass a backup directory.
- Legacy `queue.json` can be imported non-destructively with `kh db import-legacy-queue` (does not delete/edit the source file); `history.db` is legacy 0.2.0 history, currently empty and not used by the vNext API.

## 10. Not Implemented

- No video playback/streaming/Range/file-serving endpoint, no signed media URL flow, no "Watch" UI, and no direct-file download link. The user-requested feature is planned only; see [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) P1 and [KNOWN_ISSUES.md](KNOWN_ISSUES.md).
