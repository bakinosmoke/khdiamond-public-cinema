# Database Schema — KhDiamond Premium vNext

**Engine:** SQLite 3 (Python stdlib `sqlite3`)  
**Pragmas:** `PRAGMA foreign_keys = ON`, `PRAGMA journal_mode = WAL`, `PRAGMA busy_timeout = 5000`, `PRAGMA synchronous = NORMAL`  
**Security Invariant:** Zero plaintext passwords, cookies, session tokens, or raw secrets in any column (audited automatically by `verify_no_secret_columns()`).

---

## 1. Entity Relationship Overview

```text
media_items (1) ──┬── (0..1) movie_details
                  ├── (0..1) series_details
                  ├── (0..N) seasons ── (0..N) episodes
                  ├── (0..N) artwork        (optional episode_id FK)
                  ├── (0..N) people         (role: director | cast | crew)
                  ├── (0..N) media_genres ── (1) genres
                  ├── (0..N) source_records (optional episode_id FK)
                  ├── (0..N) account_media_access ── (1) accounts ── (0..N) account_sessions
                  ├── (0..N) download_jobs ──┬── (0..N) download_attempts
                  │                          └── (0..N) download_events
                  └── (0..N) media_files     (optional episode_id & job_id FKs)

Standalone operational tables: catalog_scans, settings, schema_migrations
Preserved legacy compatibility table (when upgrading existing history.db): downloads
```

---

## 2. Table Reference (20 Core Tables Across Migrations `0001`–`0003`)

| Table | Migration | Primary Key | Key Unique Constraints & Foreign Keys | Purpose |
| --- | :---: | --- | --- | --- |
| `schema_migrations` | Bootstrap | `version` | — | Tracks applied migration version, name, SHA-256 checksum, UTC timestamp. |
| `media_items` | `0001` | `id` | `UNIQUE(source_site, content_type, source_id)`, `UNIQUE(canonical_url)` | Canonical Movie / TVSeries / Special / OVA identity, multilingual titles, real synopses, separate KhDiamond/IMDb/TMDb ratings, availability state. |
| `movie_details` | `0001` | `media_item_id` | FK `media_items(id) ON DELETE CASCADE` | Movie runtime and tagline. |
| `series_details` | `0001` | `media_item_id` | FK `media_items(id) ON DELETE CASCADE` | Air dates, series status, cached season & episode counts. |
| `seasons` | `0001` | `id` | `UNIQUE(series_id, grouping, season_number)`, FK `media_items(id) ON DELETE CASCADE` | Regular seasons (`SEASON`) and `SPECIAL`/`OVA` groupings per series. |
| `episodes` | `0001` | `id` | `UNIQUE(series_id, grouping, season_number, episode_number, variant)`, partial `UNIQUE(canonical_url)`, FK `series_id`, FK `season_id` | Individual episodes preserving separate `A`/`B` variants and `SPECIAL`/`OVA` groupings. |
| `artwork` | `0001` | `id` | `UNIQUE(media_item_id, COALESCE(episode_id,''), kind, remote_url)`, FKs `media_items`, `episodes` | Poster, backdrop, gallery, and episode thumbnail URLs + local paths. |
| `people` | `0001` | `id` | `UNIQUE(media_item_id, name, role)`, FK `media_items(id) ON DELETE CASCADE` | Directors, cast, and crew separated by `role`. |
| `genres` | `0001` | `id` | `UNIQUE(slug)` | Normalized genre catalog. |
| `media_genres` | `0001` | `(media_item_id, genre_id)` | FKs `media_items`, `genres` `ON DELETE CASCADE` | Many-to-many media-to-genre link table. |
| `source_records` | `0001` | `id` | `UNIQUE(provider, content_type, source_id)`, `UNIQUE(provider, page_url)` | Provider provenance, raw content hash, last seen/synced timestamps. |
| `catalog_scans` | `0001` | `id` | Check constraint on `status` | Pagination checkpoints (`current_page`, `total_pages`, `next_cursor_url`) and honest scan status (`complete`, `partial`, `capped`, `interrupted`, `failed`). |
| `accounts` | `0002` | `id` | `UNIQUE(email_hash)` | Non-secret account metadata (`email_masked`, `email_hash`, `vault_ref`, `enabled`, `authorized`, `status`, `max_concurrency`, auth counters). |
| `account_sessions` | `0002` | `id` | FK `accounts(id) ON DELETE CASCADE` | Non-secret session metadata (`status`, `vault_key_ref`, `last_used_at`, `expires_at`, `revoked_at`). |
| `account_media_access` | `0002` | `id` | `UNIQUE(account_id, media_item_id, COALESCE(episode_id,''))`, FKs `accounts`, `media_items`, `episodes` | Independently confirmed movie/episode-to-account access map, observed qualities, denial reasons. |
| `download_jobs` | `0003` | `id` | FKs `media_items`, `episodes`, `accounts` (`ON DELETE SET NULL`) | Persistent queue state across all 14 `JobStatus` states, attempt counters, retry timestamps, progress, target/staging paths. |
| `download_attempts` | `0003` | `id` | `UNIQUE(job_id, attempt_number)`, FKs `download_jobs`, `accounts` | Per-attempt execution log with redacted error messages and error class. |
| `download_events` | `0003` | `id` | FKs `download_jobs`, `accounts` | Redacted state-transition audit trail. |
| `media_files` | `0003` | `id` | `UNIQUE(file_path)`, FKs `media_items`, `episodes`, `download_jobs` | Verified local file paths, sizes, SHA-256 checksums, container/codecs/dimensions/duration, `verification_status`. |
| `settings` | `0003` | `key` | Application guard rejects secret-like keys | Non-secret JSON-serialized application settings. |
