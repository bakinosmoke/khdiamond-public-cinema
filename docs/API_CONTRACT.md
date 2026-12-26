# KhDiamond Premium vNext — Dashboard API Contract (v1)

The FastAPI backend exposes the shared `CoreEngine` over a local-only HTTP API.
The React/TypeScript dashboard is a thin client over this contract. Every
endpoint except `/health` requires a bearer token.

## Conventions

- Base URL: `http://127.0.0.1:<port>` (default port `8790`).
- All JSON. Dates are ISO-8601 UTC strings. Enums are serialized by `.value`
  (lowercase strings such as `"movie"`, `"tv_series"`, `"queued"`, `"verified"`).
- Auth header: `Authorization: Bearer <token>`.
- Errors return `{"detail": "<message>"}` with the appropriate HTTP status.
- No endpoint returns passwords, cookies, tokens, or raw secrets. Account
  identifiers are returned masked (e.g. `ab***@example.com`).

## Auth & bootstrapping

`kh serve` prints a one-time bearer token to the console (or reads
`KHDIAMON_API_TOKEN` from the environment). The dashboard stores it in
`localStorage` and sends it on every request.

## Endpoints

### `GET /health`  (no auth)
```json
{"status": "ok", "service": "khdiamond-api", "version": "0.2.0"}
```

### `GET /api/v1/diagnostics`
Full `DiagnosticsService.collect()` report (no secrets).

### Catalog
- `GET /api/v1/catalog?type=&query=&year=&genre=&limit=&offset=` → `{items: [...], total, limit, offset}`
  Each item: `{id, content_type, source_id, canonical_url, title_khmer, title_english, title_original, year, age_rating, khdiamond_rating, imdb_rating, tmdb_rating, availability_state, metadata_synced_at, poster_url}`
- `GET /api/v1/catalog/stats` → `{"MOVIE": n, "TV_SERIES": n, "SPECIAL": n, "OVA": n, "SEASONS": n, "EPISODES": n}`
- `GET /api/v1/catalog/scans` → `{scans: [{id, scan_scope, status, current_page, total_pages, items_discovered, items_new, items_updated, error_summary, started_at, finished_at}]}`
- `GET /api/v1/genres` → `{genres: [{id, slug, name}]}`

### Media detail
- `GET /api/v1/media/{id}` → media detail bundle:
```json
{
  "media": { ...MediaItem fields..., "poster_url": "...", "backdrop_url": "..." },
  "movie": { "runtime_minutes": 84, "tagline": "..." } | null,
  "series": { "first_air_date": "...", "series_status": "...", "season_count": 1, "episode_count": 6 } | null,
  "seasons": [ { "id", "series_id", "grouping", "season_number", "title", "episode_count" } ],
  "episodes": [ { "id", "series_id", "season_id", "grouping", "season_number", "episode_number", "episode_label", "variant", "identity_code", "title", "synopsis", "runtime_minutes", "release_date", "thumbnail_url", "canonical_url" } ],
  "directors": [ { "name", "role", "character_name", "profile_url" } ],
  "cast": [ { "name", "role", "character_name", "profile_url" } ],
  "genres": [ { "id", "slug", "name" } ],
  "artwork": [ { "id", "kind", "remote_url", "local_path", "alt_text", "width", "height" } ],
  "files": [ { "id", "file_path", "file_size_bytes", "quality", "verification_status", "sha256", "duration_seconds" } ]
}
```
The identifier may be a media `id`, `source_id`, or `canonical_url`.

### Metadata ingestion
- `POST /api/v1/metadata/fetch` body `{"url": "https://khdiamond.net/..."}` →
  ingest a Movie/TVSeries/Episode page and return the detail bundle.

### Scans
- `POST /api/v1/scan` body `{"scope": "movies"|"tvshows", "max_pages": 50}` →
  run a public catalog scan (guest session) and return the resulting `CatalogScan`.

### Accounts (non-secret)
- `GET /api/v1/accounts` → `{accounts: [{id, label, email_masked, enabled, authorized, status, max_concurrency, consecutive_failures, total_auths, last_login_at, last_library_sync_at, last_error}]}`
- `POST /api/v1/accounts` body `{"email", "password", "label"?}` → register
  (credential stored in the encrypted vault; never echoed back).
- `POST /api/v1/accounts/{id}/sync` → run authorized library sync and build the
  confirmed access map; returns `{synced_items, access_mappings}`.
- `POST /api/v1/accounts/{id}/verify` → attempt login/refresh and return
  `{status}` (non-secret).
- `POST /api/v1/accounts/{id}/enable` / `/disable`
- `DELETE /api/v1/accounts/{id}`

### Selection & planning
- `POST /api/v1/plan` body `{"mode": "movies"|"series", "series_id"?, "season"?,
  "range"?, "grouping"? ("season"|"special"|"ova"), "missing_only"?, "quality"?, "confirmed_only"?}`
  → a `DownloadPlan` summary + per-item dispositions (no queue mutation):
```json
{
  "requested_quality": "720",
  "requires_bulk_confirmation": false,
  "selected_count": 1, "ready_count": 1,
  "already_downloaded_count": 0, "duplicate_job_count": 0,
  "unavailable_count": 0, "needs_reauth_count": 0,
  "estimated_total_bytes": null,
  "items": [
    { "media_id", "episode_id", "title", "source_url", "disposition",
      "assigned_account_id", "assigned_account_masked", "reason", "target_path" }
  ]
}
```
- `POST /api/v1/plan/enqueue` body `{"plan": <plan from /plan>, "confirm_bulk": true}`
  → `{"created": n, "skipped_duplicates": n}` (creates queue jobs for ready items).

### Queue
- `GET /api/v1/queue?status=&limit=&offset=` → `{jobs: [...], counts: {...}}`
  Job: `{id, media_item_id, episode_id, content_type, title, source_url,
  requested_quality, resolved_quality, assigned_account_id, status, priority,
  attempt_count, max_attempts, next_retry_at, progress_percent, segments_done,
  segments_total, bytes_downloaded, target_path, error_class, last_error,
  created_at, started_at, completed_at}`
- `GET /api/v1/queue/{id}` → job + `{attempts: [...], events: [...]}`
- `POST /api/v1/queue/{id}/pause` | `/resume` | `/cancel` → updated job
- `POST /api/v1/queue/run` body `{"once": false}` → start the background worker;
  returns `{"started": true}`. Use `GET /api/v1/queue/run/status` for
  `{running, active_job_id}`.

### Library
- `GET /api/v1/library?limit=&offset=` → `{files: [{id, media_item_id, episode_id,
  file_path, file_size_bytes, quality, container, width, height, duration_seconds,
  sha256, verification_status, verified_at}], stats: {total, verified, missing, corrupt, total_bytes}}`
- `POST /api/v1/library/reconcile` body `{"checksums": false}` →
  `{checked, verified, missing, corrupt}`
