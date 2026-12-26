# API Reference

Source of truth: route modules in `src/khdiamon/interfaces/api/routes/`, app/auth wiring in `app.py`/`auth.py`/`deps.py`, and the live runtime OpenAPI at `GET /openapi.json` (42 operations). FastAPI route functions return plain dictionaries, so response fields below were traced from source rather than OpenAPI response schemas.

## Base, Auth, and Conventions

- Base URL (live source): `http://127.0.0.1:8791`; API prefix `/api/v1`.
- **Unauthenticated:** `GET /health`, `GET /api/v1/health`, and `GET /` (JSON service descriptor when SPA serving is off; SPA `index.html` when `--serve-frontend` is used and therefore omitted from that OpenAPI schema). `GET /openapi.json` itself is served by FastAPI.
- **Authenticated:** every other route, using `Authorization: Bearer <token>`.
  - Missing header/token → `401` `{"detail":"Missing bearer token"}` with `WWW-Authenticate: Bearer`.
  - Wrong token → `401` `{"detail":"Invalid API token"}` with `WWW-Authenticate: Bearer`.
  - Token comparison is constant-time (`hmac.compare_digest`).
- Token resolution: runtime token passed to `create_app`/`_resolve_token` → `KHDIAMOND_API_TOKEN` → `KHDIAMON_API_TOKEN` → `KHD_API_TOKEN` → dev fallback `khdiamond-dev-token`. Always configure the existing token; never rely on the fallback.
- Content type: JSON request/response (`Content-Type: application/json`). SSE route returns `text/event-stream`. `DELETE` returns `204` with empty body.
- Errors use FastAPI's default shape: `{"detail": <string>}` for `HTTPException`, `{"detail":[{loc,msg,type,...}]}` (422) for Pydantic validation failures. Network/auth errors in the frontend surface `detail`/`message`.
- CORS: allowlist from `KHDIAMOND_CORS_ORIGINS` or defaults listed in [ARCHITECTURE.md](ARCHITECTURE.md); `allow_credentials=False`, all methods and request headers.
- All examples omit the token value. Do not log it.

## Endpoint Summary (42 operations)

| # | Method | Path | Auth | Purpose |
| --- | --- | --- | --- | --- |
| 1 | GET | `/` | no | JSON service descriptor (or SPA index if serving frontend) |
| 2 | GET | `/health` | no | Health check |
| 3 | GET | `/api/v1/health` | no | Compatibility alias of health |
| 4 | GET | `/api/v1/diagnostics` | yes | Diagnostics report |
| 5 | POST | `/api/v1/diagnostics/backup` | yes | Online SQLite backup |
| 6 | GET | `/api/v1/accounts` | yes | List accounts |
| 7 | POST | `/api/v1/accounts` | yes | Enroll account |
| 8 | GET | `/api/v1/accounts/blocked` | yes | List blocked-account denylist |
| 9 | POST | `/api/v1/accounts/bulk-status` | yes | Enable/disable by status group |
| 10 | POST | `/api/v1/accounts/import` | yes | Bulk import accounts |
| 11 | POST | `/api/v1/accounts/sync-all` | yes | Library sync for enabled accounts |
| 12 | POST | `/api/v1/accounts/unblock` | yes | Remove one blocked email hash |
| 13 | POST | `/api/v1/accounts/verify-all` | yes | Verify accounts by scope |
| 14 | GET | `/api/v1/accounts/{account_id}` | yes | Account detail |
| 15 | PATCH | `/api/v1/accounts/{account_id}` | yes | Update enabled flag |
| 16 | DELETE | `/api/v1/accounts/{account_id}` | yes | Delete account and block hash |
| 17 | POST | `/api/v1/accounts/{account_id}/credentials` | yes | Replace password in vault |
| 18 | POST | `/api/v1/accounts/{account_id}/enable` | yes | Enable account |
| 19 | POST | `/api/v1/accounts/{account_id}/disable` | yes | Disable account |
| 20 | GET | `/api/v1/accounts/{account_id}/sessions` | yes | Latest session metadata |
| 21 | POST | `/api/v1/accounts/{account_id}/sessions` | yes | Record session metadata |
| 22 | POST | `/api/v1/accounts/{account_id}/verify` | yes | Verify one account |
| 23 | POST | `/api/v1/accounts/{account_id}/sync` | yes | Library sync for one account |
| 24 | GET | `/api/v1/catalog` | yes | Browse/search catalog |
| 25 | POST | `/api/v1/scan` | yes | Run public movies/tvshows scan |
| 26 | GET | `/api/v1/catalog/stats` | yes | Count media by type |
| 27 | GET | `/api/v1/catalog/scans` | yes | Recent scan records |
| 28 | GET | `/api/v1/genres` | yes | List genres |
| 29 | GET | `/api/v1/media/{media_id}` | yes | Media detail bundle |
| 30 | POST | `/api/v1/metadata/fetch` | yes | Fetch/ingest metadata by URL |
| 31 | POST | `/api/v1/plan` | yes | Build download plan |
| 32 | POST | `/api/v1/plan/enqueue` | yes | Enqueue ready plan items |
| 33 | GET | `/api/v1/queue` | yes | List queue jobs and counts |
| 34 | POST | `/api/v1/queue/run` | yes | Start download worker |
| 35 | GET | `/api/v1/queue/run/status` | yes | Worker run status |
| 36 | GET | `/api/v1/events` | yes | SSE queue snapshots |
| 37 | GET | `/api/v1/queue/{job_id}` | yes | Job detail with attempts/events |
| 38 | POST | `/api/v1/queue/{job_id}/pause` | yes | Pause active job |
| 39 | POST | `/api/v1/queue/{job_id}/resume` | yes | Resume paused/retry/needs-reauth job |
| 40 | POST | `/api/v1/queue/{job_id}/cancel` | yes | Cancel non-terminal job |
| 41 | GET | `/api/v1/library` | yes | List registered local files and stats |
| 42 | POST | `/api/v1/library/reconcile` | yes | Reconcile DB file records with disk |

There is **no** stream, playback, Range, or direct-download endpoint. Library routes only return metadata.

## Health and Root

### `GET /health` and `GET /api/v1/health` (no auth)

Response: `{"status":"ok","service":"khdiamond-vnext","version":"0.2.0"}`.

### `GET /` (no auth)

- Without SPA serving: `{"service":"khdiamond-vnext","version":"0.2.0","health":"/health","api_prefix":"/api/v1"}` (this is the live source backend behavior).
- With `--serve-frontend`: returns `frontend/dist/index.html`; a catch-all route serves static files from `dist`, rejects traversal, 404s `/api/*` and `/health`, otherwise returns `index.html` for client-side routes.

## Diagnostics

### `GET /api/v1/diagnostics`

Returns the `DiagnosticsReport` dataclass fields:

`package_version` (string), `python_version` (string), `platform_name` (string), `db_integrity_ok` (bool), `applied_migration_versions` (string[]), `pending_migration_versions` (string[]), `secret_column_violations` (string[]), `ffmpeg_available` (bool), `ffprobe_available` (bool), `curl_cffi_version` (string|null), `cryptography_version` (string|null), `bs4_version` (string|null), `library_root_writable` (bool), `library_free_mb` (int|null), `media_counts` (object: media type → int), `account_total` (int), `account_enabled` (int), `queue_counts` (object: status → int plus `total`), `verified_files_count` (int).

Side effect: writes and deletes a `.khd_write_probe` file under the library root to test writability. No secret values are included.

### `POST /api/v1/diagnostics/backup`

No body. Creates `data/backups/khdiamond-<UTC YYYYMMDDTHHMMSSZ>.db` using SQLite online backup.

Response: `{"backup_path": string, "size_bytes": int, "created_at": ISO-8601 string}`.

## Accounts

Common serialization `_account_to_dict`:

```json
{
  "id": "string", "label": "string|null", "email_masked": "string",
  "enabled": true, "authorized": true, "status": "unknown|valid|invalid|needs_reauth|disabled",
  "max_concurrency": 1, "consecutive_failures": 0, "total_auths": 0,
  "last_login_at": "ISO|null", "last_library_sync_at": "ISO|null", "last_error": "string|null"
}
```

Session serialization: `{"id","account_id","status","last_used_at","last_verified_at","expires_at","revoked_at","failure_reason"}` (`status`: `active|expired|revoked|invalid|unknown`). No passwords/cookies are returned.

Request models:

- `CreateAccountRequest`: `email` (string, 3–254, required), `password` (string, 1–512, required), `label` (string ≤120|null, default null), `enabled` (bool, default true).
- `UpdateAccountRequest`: `enabled` (bool|null), `password` (string, 1–512|null).
- `ImportAccountsRequest`: `lines` (string|null), `accounts` (array of `CreateAccountRequest`, default []), `enabled` (bool, default true).
- `SessionStatusRequest`: `status` (string, default `"active"`), `reason` (string|null), `expires_at` (string|null).
- `VerifyAllAccountsRequest`: `scope` (string, default `"enabled"`; allowed `enabled|unknown|needs_reauth|all`).
- `BulkAccountStatusRequest`: `action` (string, default `"disable_failed"`; allowed `disable_failed|enable_valid|enable_all`).
- Unblock body: free-form object with required non-empty `email_hash` string.

### `GET /api/v1/accounts`
Response `{"accounts": [account...]}` (all accounts, enabled and disabled).

### `POST /api/v1/accounts`
Body `CreateAccountRequest`. Enrolls account, stores password in vault (`acct:<hash>`), upserts metadata. Returns `account`.
Errors: `400` `{"detail": message}` on `ValueError` (e.g. no password, invalid email, identifier permanently blocked in `blocked_accounts`); `500` `{"detail": str(exc)}` on unexpected errors.

### `POST /api/v1/accounts/import`
Body `ImportAccountsRequest`. Parses `lines` as `email:password` (skipping blank/`#` lines; malformed lines become errors `line N: expected email:password format`) and appends `accounts` entries. Batch-enrolls with one vault batch write.

Response: `{"imported": int, "errors": string[], "accounts": [account...]}`. If no entries and no parse errors → `400` `{"detail":"Provide at least one email:password line or account entry"}`. Per-entry errors include invalid email, missing password, permanently blocked (`line N: ...`). Duplicate/blocked handling follows `AccountService.enroll_accounts_batch`.

### `POST /api/v1/accounts/sync-all`
No body. Iterates enabled accounts, calls library sync for each.
Response: `{"synced_accounts": int, "total_items": int, "total_mappings": int, "errors": string[]}` (errors formatted `"<email_masked>: <error>"`).

### `POST /api/v1/accounts/verify-all`
Optional body `VerifyAllAccountsRequest` (null allowed). `scope` selects targets: `enabled` (default; only enabled), `all` (includes disabled), `unknown` (status unknown), `needs_reauth` (status `needs_reauth` or `invalid`).
For each target: disabled accounts report `disabled`; otherwise session is verified via `SessionPool.verify_session` (or `get_session`), active session recorded and status becomes `valid`; failures invalidate cached session, record `needs_reauth`.
Response: `{"scope": string, "checked": int, "valid": int, "needs_reauth": int, "disabled": int, "results": [{"id","email_masked","status"}]}`.
Errors: `400` for invalid scope (`Invalid verify scope: <scope>. Expected enabled, unknown, needs_reauth, or all.`).

### `POST /api/v1/accounts/bulk-status`
Body `BulkAccountStatusRequest`.
- `disable_failed`: disables enabled accounts with status `needs_reauth` or `invalid`.
- `enable_valid`: enables disabled accounts with status `valid`.
- `enable_all`: enables every disabled account.
Response: `{"action": string, "updated": int}`. `400` for invalid action.

### `POST /api/v1/accounts/unblock`
Body `{"email_hash": string}`. Removes denylist entry. Response: `{"email_hash": string, "unblocked": bool}`. `400` `{"detail":"email_hash is required"}` if missing/empty.

### `GET /api/v1/accounts/blocked`
Response: `{"blocked": [row...]}` where each row is a raw `blocked_accounts` record: `id, email_hash, reason, blocked_at, blocked_by, source_account_id` (source id may be null). Define route ordering: static `/accounts/blocked` is registered before `/accounts/{account_id}`.

### `GET /api/v1/accounts/{account_id}`
Returns `account`; `404` `{"detail":"Account not found"}`.

### `PATCH /api/v1/accounts/{account_id}`
Body `UpdateAccountRequest`. Updates `enabled` when non-null. The `password` field is **ignored** here (use `/credentials`). Returns updated `account`; `404` if not found.

### `DELETE /api/v1/accounts/{account_id}`
Returns `204` empty body. `AccountService.remove_account` first adds the email hash to `blocked_accounts` (reason = `last_error` or `"removed by operator"`), deletes the account row (cascades sessions/access via FKs), and deletes the vault entry if the account and `vault_ref` exist. `404` `{"detail":"Account not found"}` if missing.

### `POST /api/v1/accounts/{account_id}/credentials`
Body `UpdateAccountRequest`; requires non-null `password` (else `400` `{"detail":"No password supplied for credential update"}`). `404` if account missing. Stores credentials in vault at `account.vault_ref` when vault and ref exist, invalidates cached session, marks `needs_reauth` with error `credentials updated` (errors suppressed). Response `{"id": account_id, "updated": true}`. Vault storage failure → `500` `{"detail":"Failed to store password: ..."}`.

### `POST /api/v1/accounts/{account_id}/enable` / `POST /api/v1/accounts/{account_id}/disable`
No body. Sets `enabled` true/false, returns updated `account`; `404` `{"detail":"Account not found"}`.

### `GET /api/v1/accounts/{account_id}/sessions`
Returns a JSON list (not an object): `[]` if account has no session, otherwise `[session]` for the latest session. `404` if account missing.

### `POST /api/v1/accounts/{account_id}/sessions`
Body `SessionStatusRequest`. Validates `status` against `SessionStatus` (`active|expired|revoked|invalid|unknown`); invalid → `400` `{"detail":"Invalid session status: <value>"}`. Records session metadata (`reason` stored as `failure_reason`; `expires_at` as given). `expired` sets account `needs_reauth`; `active` sets account `valid`. Response: session object. `404` if account missing.

### `POST /api/v1/accounts/{account_id}/verify`
No body. `404` if account missing. Runs `_verify_single_account` (disabled → no-op status `disabled`; verifies session, updates account status/session; failures invalidate + `needs_reauth`). Response: `{"status": "valid"|"needs_reauth"|"disabled"}` (no HTTP error on verification failure).

### `POST /api/v1/accounts/{account_id}/sync`
No body. `404` if account missing; `400` `{"detail":"Account is disabled"}` if disabled. Runs `LibrarySyncService.sync_account`. On sync error → `502` `{"detail": error}`. Response: `{"account_id": string, "synced_items": int, "access_mappings": int}`.

## Catalog, Genres, Scans, Media, Metadata

Media summary object (`_media_item_summary`) used in catalog list:

```json
{
  "id": "string", "content_type": "MOVIE|TV_SERIES|SPECIAL|OVA",
  "source_id": "string", "canonical_url": "string",
  "title_khmer": "string|null", "title_english": "string|null", "title_original": "string|null",
  "year": 2024, "age_rating": "string|null",
  "khdiamond_rating": 7.5, "imdb_rating": 7.1, "tmdb_rating": 7.0,
  "availability_state": "string", "metadata_synced_at": "ISO|null",
  "poster_url": "string|null"
}
```

Scan object (`_scan_to_dict`): `id, provider, scan_scope, account_id, status, started_at, finished_at, current_page, total_pages, next_cursor_url, items_discovered, items_new, items_updated, error_summary`.

### `GET /api/v1/catalog`
Query params:
- `type`: optional string; accepted (case-insensitive) `MOVIE|MOVIES`, `TV_SERIES|SERIES|TVSHOWS`, `SPECIAL`, `OVA`; invalid → `400` `{"detail":"Unsupported content type: <raw>"}`.
- `query` or `q`: optional search string; `query` takes precedence when both given.
- `year`: optional int; `genre`: optional genre slug.
- `limit`: int default 24, 1–200; `offset`: int default 0, ≥0 (out of range → 422).

Response: `{"items": [media summary...], "total": int, "limit": int, "offset": int}`. `total` counts all matching rows (loaded up to 10,000 before slicing), not just the page.

### `GET /api/v1/catalog/stats`
Response: `{"MOVIE": int, "TV_SERIES": int, "SPECIAL": int, "OVA": int, "SEASONS": int, "EPISODES": int}`.

### `GET /api/v1/catalog/scans`
Query `limit` int default 20, 1–200. Response: `{"scans": [scan...]}` most recent first.

### `GET /api/v1/genres`
Response: `{"genres": [{"id": string, "slug": string, "name": string}]}` (currently empty in data).

### `POST /api/v1/scan`
Body `ScanRequest`: `scope` string pattern `^(movies|tvshows)$` default `"movies"` (invalid → 422); `max_pages` int 1–500 default 50; `timeout` int 5–120 default 30. Creates a scan row and runs public catalog scan via a fresh session; closes session in `finally`. Returns scan object. Scan-level failures are reflected in `status` (`complete|partial|capped|interrupted|failed`) and `error_summary` rather than HTTP errors; validation errors are 422. Current live data: `movies` scans return 0 items, `tvshows` discovers 73.

### `GET /api/v1/media/{media_id}`
Path captures `media_id` (including `/` via `:path`). `404` `{"detail":"Media not found"}`. Response detail bundle:

- `media`: `id, content_type, source_id, canonical_url, title_khmer, title_english, title_original, synopsis_khmer, synopsis_english, release_date, year, age_rating, khdiamond_rating, imdb_rating, tmdb_rating, availability_state, metadata_synced_at, poster_url, backdrop_url`.
- `movie`: `{runtime_minutes, tagline}` or null.
- `series`: `{first_air_date, series_status, season_count, episode_count}` or null (season/episode counts are lengths of loaded bundle lists).
- `seasons`: `[{id, series_id, grouping, season_number, title, episode_count}]`.
- `episodes`: `[{id, series_id, season_id, grouping, season_number, episode_number, episode_label, variant, identity_code, title, synopsis, runtime_minutes, release_date, thumbnail_url, canonical_url}]`.
- `directors` and `cast`: `[{name, role, character_name, profile_url}]`.
- `genres`: `[{id, slug, name}]`.
- `artwork`: `[{id, kind, remote_url, local_path, alt_text, width, height}]`.
- `files`: registered library files for this media: `[{id, media_item_id, episode_id, file_path, file_size_bytes, quality, verification_status, sha256, duration_seconds}]`.

Poster/backdrop URLs are derived from first matching artwork; `files` comes from `LibraryService.list_files(media_item_id=...)`.

### `POST /api/v1/metadata/fetch`
Body `FetchMetadataRequest`: `url` string min 8, max 2048. Calls `engine.metadata.fetch_and_ingest_url(url.strip())`.
- Success: detail bundle (same shape as `GET /media/{id}`).
- `FetchError`/`ValueError` → `400` `{"detail": str(exc)}`.
- Other exceptions → `502` `{"detail": str(exc)}`.

## Planner and Enqueue

`PlanRequest` body fields and defaults: `mode` `"movies"` (else branch; only `"movies"` and `"series"` supported, otherwise `400` `Unsupported mode: ...`), `media_id` string|null, `series_id` string|null, `season` int|string|null, `range` string|null, `grouping` string|null, `episode_ids` string[] (default []), `missing_only` bool false, `quality` string `"720"`, `confirmed_only` bool false.

Plan item object: `{"media_id","episode_id","title","source_url","disposition","assigned_account_id","assigned_account_masked","reason","target_path"}`. `disposition` values: `ready`, `already_downloaded`, `duplicate_job`, `unavailable`, `needs_reauth`. `reason` empty string becomes null.

### `POST /api/v1/plan`
- `mode="movies"`: if `media_id` provided, fetch it (`404` `{"detail":"Movie not found"}` if missing) and use it as sole target; otherwise `SelectionService.select_movies(confirmed_only, not_downloaded_only=missing_only)` (up to 500).
- `mode="series"`: requires `series_id` (`400` `{"detail":"series_id is required for series mode"}`); `season` empty/null/`"all"` → all seasons, otherwise integer; invalid season → `400` `{"detail":"season must be an integer or 'all'"}`. `grouping` optional matched case-insensitively against `EpisodeGrouping` values/names (`SEASON`, `SPECIAL`, `OVA`); invalid → `400` `{"detail":"Unsupported grouping: <value>"}`. `range` parsed as `S01E01-S01E12`/single token (invalid → `400` detail from ValueError). `episode_ids` filters to those IDs. `missing_only` skips already verified; `confirmed_only` requires confirmed/in-library access. Unknown series returns empty targets (not 404).
- Builds plan via `engine.planner.build_plan(targets, quality=quality)` (defaults quality `"720"` when blank).

Response plan:
```json
{
  "requested_quality": "720",
  "requires_bulk_confirmation": false,
  "selected_count": 0, "ready_count": 0,
  "already_downloaded_count": 0, "duplicate_job_count": 0,
  "unavailable_count": 0, "needs_reauth_count": 0,
  "estimated_total_bytes": null,
  "items": []
}
```
`requires_bulk_confirmation` is true when `ready_count >= 10` (`DownloadPlanner.BULK_CONFIRM_THRESHOLD`). Does not mutate queue/files.

### `POST /api/v1/plan/enqueue`
Body `EnqueuePlanRequest`: `plan` (required object), `confirm_bulk` bool default false.

Takes `plan.items` where `disposition == "ready"` (drops others). If ready count ≥ 10 and `confirm_bulk` is false → `400` `{"detail":"Bulk enqueue of N items requires confirm_bulk=true"}`. The frontend `enqueuePlan()` wrapper always sends `confirm_bulk: true` (see [KNOWN_ISSUES.md](KNOWN_ISSUES.md) KI-12). For each ready item: skips if `media_id` missing or media not found (counts as `skipped_duplicates`); resolves episode if `episode_id`; title = item.title or media display title; source_url = item.source_url or episode/media canonical URL; quality = item.requested_quality or plan.requested_quality or `"720"`; calls `queue.enqueue_item()` (active duplicate for same media/episode/quality returns existing and counts skipped). Response: `{"created": int, "skipped_duplicates": int}`.

**Side effect:** creates `queued` jobs, `download_events` `job_queued`. Does not start worker.

## Queue and Events

Job serialization:
```json
{
  "id": "string", "media_item_id": "string", "episode_id": "string|null",
  "content_type": "MOVIE|TV_SERIES|SPECIAL|OVA", "title": "string",
  "source_url": "string", "requested_quality": "720", "resolved_quality": "string|null",
  "assigned_account_id": "string|null",
  "status": "queued|downloading|completed|...",
  "priority": 0, "attempt_count": 0, "max_attempts": 3,
  "next_retry_at": "ISO|null", "progress_percent": 0.0,
  "segments_done": 0, "segments_total": 0, "bytes_downloaded": 0,
  "target_path": "string|null", "error_class": "string|null", "last_error": "string|null",
  "created_at": "ISO", "started_at": "ISO|null", "completed_at": "ISO|null"
}
```
Status values from model: `discovered, planned, queued, waiting, downloading, processing, verifying, completed, retry_wait, paused, cancelled, failed, unavailable, needs_reauth`.

Attempt serialization: `{"id","job_id","attempt_number","account_id","started_at","finished_at","outcome","error_class","error_message","bytes_transferred"}`.
Event serialization: `{"id","job_id","event_type","account_id","from_status","to_status","message","created_at"}`.

### `GET /api/v1/queue`
Query: `status` optional (validated as `JobStatus` value; invalid → `400` `{"detail":"Invalid job status: <raw>"}`); `limit` 1–500 default 200; `offset` ≥0 default 0. Loads `offset+limit` then slices.
Response: `{"jobs": [job...], "counts": {<each status>: int, "total": int}}` (`counts` includes zero for all 14 statuses plus `total`).

### `POST /api/v1/queue/run`
Optional body `{"once": bool}` (default false; body may be omitted). Starts `DownloadWorker` background thread unless already running.
Response: `{"started": bool, "active_job_id": string|null}`. If already running: `{"started": false, "active_job_id": <current>}`. `once=true` processes one job per loop iteration (the worker run loop breaks after one processed job).

### `GET /api/v1/queue/run/status`
Response: `{"running": bool, "active_job_id": string|null}`.

### `GET /api/v1/events`
Server-Sent Events stream. Query: `once` bool default false; `interval` float 0.25–30.0 default 2.0 (out of range → 422). Headers `Cache-Control: no-cache`, `X-Accel-Buffering: no`.
Each iteration emits:
```
event: queue_snapshot
data: {"running": bool, "active_job_id": string|null, "counts": {<statuses>, "total": int}, "jobs": [job... up to 100]}
```
Then sleeps `interval` unless `once=true`, which emits once and ends. Stream stays open until client disconnects cancel it.

### `GET /api/v1/queue/{job_id}`
Response: `{"job": job, "attempts": [attempt...], "events": [event...]}`. `404` `{"detail":"Job not found"}`. Route is registered after static `/queue/run*` paths so those are not captured.

### `POST /api/v1/queue/{job_id}/pause`
No body. Pauses job only if its status is in `ACTIVE_JOB_STATUSES` (`planned, queued, waiting, downloading, processing, verifying, retry_wait, paused`); otherwise `404` `{"detail":"Job not found or not active"}`. Sets status `paused` and records `job_paused`. Response: job object.

### `POST /api/v1/queue/{job_id}/resume`
No body. Allowed from `paused`, `retry_wait`, or `needs_reauth`; sets status `queued`, clears `next_retry_at` and `last_error`; records `job_resumed`. Otherwise `404` `{"detail":"Job not found or not resumable"}`. Response: job object. Does not start worker.

### `POST /api/v1/queue/{job_id}/cancel`
No body. Allowed for any non-`completed`, non-`cancelled` job (including failed/unavailable); sets status `cancelled`, `error_class=cancelled`, `last_error="cancelled by user"`; records `job_cancelled`. Otherwise `404` `{"detail":"Job not found or already terminal"}`. Response: job object.

## Library

Library file serialization: `{"id","media_item_id","episode_id","file_path","file_size_bytes","quality","container","width","height","duration_seconds","sha256","verification_status","verified_at"}` where `verification_status` is `unverified|verified|missing|corrupt`.

Stats object: `{"total": int, "verified": int, "missing": int, "corrupt": int, "total_bytes": int}` (`total_bytes` sums only verified files).

### `GET /api/v1/library`
Query: `limit` 1–500 default 50; `offset` ≥0 default 0. Loads all file rows, slices page, computes stats.
Response: `{"files": [file...], "stats": stats, "total": int, "limit": int, "offset": int}`.

### `POST /api/v1/library/reconcile`
Requires admin auth (`1122` admin unlock token or API bearer token). Optional body `{"checksums": bool}` (default false; body may be omitted). Compares every DB file record to disk: missing file → status `missing`; size ≤0 → `corrupt`; if `checksums=true` and stored SHA-256 mismatches → `corrupt`; otherwise marks non-verified rows `verified` and counts verified.
Response: `{"checked": int, "verified": int, "missing": int, "corrupt": int}`.

## Public Auth, Admin Lock & Bulk Account Cleanup

### `POST /api/v1/auth/admin/unlock` (Public)
Body: `{"password": string}`. Verifies against `KHDIAMOND_ADMIN_PASSWORD` (default `1122`) using constant-time comparison and returns a signed 24-hour admin bearer token:
`{"unlocked": true, "token": "adm_...", "expires_at": int}`. Returns `401` on wrong password.

### `GET /api/v1/auth/admin/status` (Public)
Returns `{"unlocked": bool, "public_mode": true, "shared_accounts_enabled": int, "shared_accounts_valid": int}`.

### `GET /api/v1/public/summary` (Public)
Safe aggregate counts for the public home screen (never exposes emails, paths, or credentials):
`{"movies": int, "series": int, "episodes": int, "playable_files": int, "total_library_bytes": int, "shared_accounts_enabled": int, "shared_accounts_valid": int}`.

### `POST /api/v1/accounts/remove-invalid` (Admin Auth Required)
Optional body `{"include_disabled": bool}` (default `false`). Invalidates cached sessions, blocks & removes all accounts in `needs_reauth` or `invalid` status (and `disabled` when `include_disabled=true`), and purges their encrypted vault entries.
Response: `{"removed": int, "removed_ids": [str...], "removed_accounts": [str...], "remaining": int}`.

## Public Streaming & Fast Downloads

### `GET|HEAD /api/v1/media-files/{file_id}/stream` (Public)
Streams a local media file in `1 MiB` chunks with `Accept-Ranges: bytes`, `ETag`, and full **HTTP `206 Partial Content`** byte-range seeking (`416` on invalid range). Resolves relocated `KhDiamond_Library/` paths automatically.

### `GET|HEAD /api/v1/media-files/{file_id}/download` (Public)
Fast direct file download with RFC 5987 UTF-8 `Content-Disposition: attachment; filename*=UTF-8''...` and full **HTTP `206 Partial Content`** Range support for multi-connection download accelerators and pause/resume.

### `GET /api/v1/stream/media/{media_id}/info` (Public)
Query: optional `episode_id`. Returns available local files on disk, whether live HLS streaming via the shared account pool is available (`can_live_stream`, `live_hls_url`), and any active download job progress.

### `GET /api/v1/stream/media/{media_id}/playlist.m3u8` & `GET /api/v1/stream/hls/{stream_id}/{seg_index}.ts` (Public)
On-demand VOD HLS playlist and MPEG-TS segment proxy backed by the default shared account pool. Credentials, cookies, and upstream stream tokens remain strictly server-side.

### `POST /api/v1/public/prepare-download` & `GET /api/v1/public/jobs/{job_id}` (Public)
Allows public viewers to download any movie/episode owned by the shared account pool. Returns `status="ready"` immediately when cached on disk, or enqueues and auto-starts the parallel download worker and reports redacted live progress (`job_id`, `progress_percent`, `segments_done`, `segments_total`, `download_url`).
