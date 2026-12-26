# Core Engine Architecture — KhDiamond Premium vNext

**Phase:** Phase 4 — Core Engine, Domain Models and Database  
**Workspace:** `d:\Khdiamon\khdiamond-vnext\`  
**Architecture Style:** Single Modular Monolith (zero React/HTTP/FastAPI coupling in Core)

---

## 1. Layered Modular Monolith Overview

```text
Thin Interfaces (CLI today; FastAPI /api/v1, React/TS UI, optional Telegram Bot later)
        │
        ▼
  CoreEngine  (src/khdiamon/core/engine.py)
        ├── MediaService          (core/metadata/service.py)
        ├── MetadataService       (core/metadata/service.py)
        ├── CatalogService        (core/catalog/service.py)
        ├── AccountService        (core/accounts/service.py)
        ├── AccessMappingService  (core/accounts/service.py)
        ├── SelectionService      (core/selection/service.py)
        ├── DownloadPlanner       (core/selection/planner.py)
        ├── DownloadQueueService  (core/queue/service.py)
        ├── LibraryService        (core/library_files/service.py)
        └── DiagnosticsService    (diagnostics/service.py)
        │
        ▼
  Storage & Repositories  (src/khdiamon/storage/)
        ├── Database (WAL, PRAGMA foreign_keys=ON, savepoints, online backup)
        ├── Migrations (schema_migrations + checksum verification + snapshots)
        ├── MediaRepository
        ├── CatalogScanRepository
        ├── AccountRepository     (strictly non-secret metadata only)
        ├── DownloadJobRepository (secret-scrubbed attempts & events)
        ├── MediaFileRepository
        └── SettingsRepository    (rejects secret-like keys)
        │
        ▼
  Preserved 0.2.0 Transfer & Parsing Primitives  (src/khdiamon/)
        ├── catalog.py (URL validation, HTMLParser pagination, iter_catalog)
        ├── network.py (fail-closed dooplay_login, HLS resolver, UnsupportedPlaylistError)
        ├── download.py (shared AsyncSession, SHA-256 resume.json, atomic .part)
        ├── ffmpeg.py (ffprobe_meta, concat, remux, bracket-safe split_file)
        ├── security.py (is_safe_http_url, safe_error_text, mask_email, atomic_write_text)
        └── accounts.py, store.py, queue.py, config.py, util.py
```

---

## 2. Domain Models (`src/khdiamon/core/models/`)

All 18 canonical domain models are implemented as strongly typed dataclasses with ISO-8601 UTC timestamps (`utc_now()`) and opaque IDs (`new_id()`):

- **Media & Metadata (`models/media.py`)**: `MediaItem`, `Movie`, `TVSeries`, `Season`, `Episode`, `Special`, `OVA`, `Artwork`, `Person`, `Genre`, `SourceRecord`, `CatalogScan`.
- **Accounts & Access (`models/account.py`)**: `Account` (only `email_masked`, `email_hash`, `vault_ref` — no password field), `AccountSessionMetadata` (only non-secret lifecycle metadata & `vault_key_ref`), `AccountMediaAccess`.
- **Queue & Files (`models/jobs.py`)**: `DownloadJob`, `DownloadAttempt`, `DownloadEvent`, `MediaFile`.
- **Enums (`models/common.py`)**: `ContentType`, `EpisodeGrouping`, `MediaState`, `AccountStatus`, `SessionStatus`, `AccessState`, `ScanStatus`, `JobStatus`, `ErrorClass`, `FileVerificationStatus`.

### Enforced Identity Invariants
1. `Movie`, `TVSeries`, `Special`, and `OVA` are distinct `ContentType` values; a Season is never counted as a Movie.
2. `MediaRepository.upsert_media_item()` matches strictly by `(source_site, content_type, source_id)` or `canonical_url` — **never by title**, preventing false merging of distinct works sharing a title.
3. `Episode` identity includes `(series_id, grouping, season_number, episode_number, variant)`. `Episode 1 (A)` (`S01E01-A`) and `Episode 1 (B)` (`S01E01-B`) remain separate database records with separate source URLs.
4. `Special` (`EpisodeGrouping.SPECIAL`, `SP01`) and `OVA` (`EpisodeGrouping.OVA`, `OVA01`) remain separate from regular numbered seasons (`EpisodeGrouping.SEASON`).
5. One `MediaItem` or `Episode` may have multiple independent `AccountMediaAccess` mappings across different authorized accounts without duplicating the media entry.

---

## 3. Core Services & Responsibilities

| Service | Module | Key Operations |
| --- | --- | --- |
| `MediaService` | `core/metadata/service.py` | CRUD & detail projections (`MediaDetailBundle`), content-type counts, filtered queries. |
| `MetadataService` | `core/metadata/service.py` | Ingests KhDiamond metadata payloads (`schema 1.0`) transactionally; never invents missing fields. |
| `CatalogService` | `core/catalog/service.py` | Checkpointed public catalog scans via `khdiamon.catalog.iter_catalog`; tracks `COMPLETE` vs `CAPPED`/`PARTIAL`/`INTERRUPTED`; marks public entries `DISCOVERED` (never auto-downloadable). |
| `AccountService` | `core/accounts/service.py` | Registers non-secret account metadata & `AccountSessionMetadata`; updates auth health & `NEEDS_REAUTH` status on expiry. |
| `AccessMappingService` | `core/accounts/service.py` | Records independently confirmed access and `DENIED` states; `select_eligible_account()` chooses the best account automatically **only among confirmed, enabled, authorized accounts with active sessions and free concurrency**. |
| `SelectionService` | `core/selection/service.py` | Selects movies (all, confirmed, missing, filtered by year/genre/query/since), series episodes (entire series, season, `S01E01-S01E12` range, Specials, OVA, missing), and failed jobs. |
| `DownloadPlanner` | `core/selection/planner.py` | Builds a pre-queue `DownloadPlan` classifying each item as `ready`, `already_downloaded`, `duplicate_job`, `unavailable`, or `needs_reauth`, with target paths and bulk confirmation flags. |
| `DownloadQueueService` | `core/queue/service.py` | SQLite persistent queue with duplicate prevention, pause/resume/cancel, startup crash recovery, error-class transitions (`SESSION_EXPIRED -> NEEDS_REAUTH`, `ENTITLEMENT_DENIED -> UNAVAILABLE`, bounded transient `RETRY_WAIT`), and verified-file-only completion. |
| `LibraryService` | `core/library_files/service.py` | Deterministic `Movies/` & `Series/Season XX/`/`Specials/`/`OVA/` path organizer, real file + SHA-256 + optional `ffprobe` verification, and disk-to-DB reconciliation (`MISSING`/`CORRUPT`). |
| `DiagnosticsService` | `diagnostics/service.py` | Sanitized health report: Python/OS/package version, SQLite integrity, migrations, zero-secret-column check, FFmpeg/FFprobe, `curl_cffi`/`cryptography`/`bs4`, disk free space, counts. |

---

## 4. Unified CLI Integration

Existing `0.2.0` commands (`status`, `accounts`, `verify`, `history`, `download`, `diag`, and interactive shell) remain intact. New vNext core commands registered in `src/khdiamon/interfaces/cli/core_commands.py`:
- `kh db status | migrate | backup -o FILE | import-legacy-queue [--file FILE]`
- `kh catalog list | stats | scans`
- `kh metadata show <id> | import-json <file>`
- `kh plan --all-movies | --series <id> [--season N] [--range S01E01-S01E12] [--specials|--ova] [--missing-only] [--quality Q] [--enqueue] [--confirm-bulk]`
- `kh queue list | recover | pause <id> | resume <id> | cancel <id>`
- `kh library list | reconcile [--checksums]`
