# Project Status — 2026-12-24

## Identity

- **Project:** KhDiamond Premium vNext (package `khdiamon`, version `0.2.0` from `pyproject.toml` and `GET /health`)
- **Source project (preserved):** `~/projects/khdiamon-project-full` → `/data/data/com.termux/files/home/projects/khdiamon-project-full`
- **Portable handoff copy:** `/storage/emulated/0/khdiamon-project-full`
- **Git:** none (no `.git` directory; not a repository)
- **Python:** 3.14.11 (`.venv` with `include-system-site-packages = true`), runtime deps installed
- **Node / npm:** v24.24.0 / 12.2.3
- **FFmpeg:** 9.1 available (`ffmpeg` and `ffprobe` on PATH)

## Verified Runtime State (source environment at handoff)

| Item | Verified value |
| --- | --- |
| Backend | `http://127.0.0.1:8791`, running key `kh api serve --host 127.0.0.1 --port 8791` (PID 23555 at handoff time) |
| Frontend | `http://127.0.0.1:4173`, running `vite preview` from `frontend/` (PID 23566 at handoff time) |
| `GET /health` | `200 {"status":"ok","service":"khdiamond-vnext","version":"0.2.0"}` |
| `GET /` (backend) | `200` JSON service descriptor (live backend was started without `--serve-frontend`) |
| `GET /openapi.json` | `200`, 30,022 bytes, 42 operations |
| Auth | Missing token → `401 {"detail":"Missing bearer token"}`; wrong token → `401 {"detail":"Invalid API token"}`; valid token reads succeed; `/health` and `/api/v1/health` are unauthenticated |
| Frontend preview root | `200`, clean Vite `index.html` 500 bytes; assets `index-FLUFq-af.js` 249,110 bytes, `index-D_QNF-5k.css` 19,000 bytes |
| Token file | Exists at `~/.config/khdiamond/api.token`; not copied; value never printed |

## Verified Database State

Checked using the SQLite online backup API on a temporary copy (source untouched): `PRAGMA integrity_check` = `ok`, `PRAGMA foreign_key_check` = `[]`, 20 user tables, no secret-column violations (from diagnostics).

**Applied migrations (4):**

| Version | Name | Applied at (UTC) |
| --- | --- | --- |
| `0001` | `initial_catalog_and_media` | `2026-12-04T17:27:53+00:00` |
| `0002` | `accounts_sessions_and_access` | `2026-12-04T17:27:53+00:00` |
| `0003` | `queue_files_and_settings` | `2026-12-04T17:27:53+00:00` |
| `0004` | `blocked_accounts_denylist` | `2026-12-23T11:00:15+00:00` |

Pending migrations: none.

**Row counts:**

| Table | Rows |
| --- | ---: |
| `media_items` | 203 (130 `MOVIE`, 73 `TV_SERIES`; movie state `in_account_library`, series state `discovered`) |
| `episodes` | 0 |
| `seasons` | 0 |
| `series_details` | 73 |
| `source_records` | 73 (`TV_SERIES` only) |
| `artwork` | 73 (posters for series) |
| `genres` / `media_genres` | 0 / 0 |
| `movie_details` / `people` | 0 / 0 |
| `accounts` | 16 (all `status=valid`, all `enabled=1`) |
| `blocked_accounts` | 6 |
| `account_sessions` | 49 (all `active`) |
| `account_media_access` | 209 (all `in_library`) |
| `download_jobs` | 2 (both `completed`) |
| `download_attempts` | 2 (both `succeeded`) |
| `download_events` | 6 |
| `media_files` | 2 (both `verified`) |
| `catalog_scans` | 5 |
| `settings` | 0 |
| `schema_migrations` | 4 |

**Library files (2,624,546,364 bytes total; DB-stored SHA-256 values verified during handoff copy):**

- `KhDiamond_Library/Movies/Dune _ សង្គ្រាមភពខ្សាច់/Dune _ សង្គ្រាមភពខ្សាច់.mp4` — 1,589,261,948 bytes; DB quality `1920x1080`; `ffprobe` H.264 + AAC, actual video 1920x800, duration ~9,329.7 s, **format `mpegts`**
- `KhDiamond_Library/Movies/អាផាតមិនខ្មោចកាន់/អាផាតមិនខ្មោចកាន់.mp4` — 1,035,284,416 bytes; DB quality `1280x720`; `ffprobe` H.264 + AAC, actual video 1280x534, duration ~6,205.3 s, **format `mpegts`**

**Catalog scans:** 5 total. All `public_movies` scans (`3`) discovered 0 items, completed. All `public_tvshows` scans (`2`) completed, 73 items discovered. The 130 movies came from account library sync (`LibrarySyncService`), with title/URL/state only — no poster, genres, cast, runtime, or source record. `media_items.metadata_synced_at` is set for all 130 movies, but detail tables are empty.

## Verification Results (this handoff)

| Check | Result |
| --- | --- |
| Backend tests (`pytest`) | **254 passed, 1 warning** in 20.60 s (offline; `StarletteDeprecationWarning` about `httpx`/TestClient) |
| Backend test command note | Project `.venv` does not contain `pytest`; run used `PYTHONPATH="src:$HOME/linkx-venv/lib/python3.14/site-packages"` with `.venv/bin/python` (pytest 9.2.0 from sibling venv) |
| Frontend TypeScript check | `npx tsc --noEmit` → passed (no output) |
| Frontend production build | `npm run build` → passed; `dist/index.html` 500 bytes, CSS 19.00 kB, JS 249.11 kB |
| DB integrity | `integrity_check=ok`, `foreign_key_check=[]` on consistent snapshot |
| Auth smoke tests | Missing/wrong token → 401 with exact details; valid token stats/diagnostics/queue/library/accounts → 200 |
| Live API/UI smoke | `/health` 200; frontend preview root 200 and serves clean 500-byte `index.html` |
| Doc links / copy integrity | Recorded in [HANDOFF_TO_CLAUDE.md](HANDOFF_TO_CLAUDE.md) after staging and swap |

## Earlier Fixes Preserved (not redone)

- **Backend auth:** constant-time token comparison (`hmac.compare_digest`), explicit `401` messages `Missing bearer token` / `Invalid API token`, `WWW-Authenticate: Bearer`; runtime-token priority over environment variables over dev fallback.
- **Frontend auth/token handling:**
  - `frontend/src/settings.ts`: `normalizeToken()` removes BOM/zero-width characters, whitespace/newlines, pasted `Authorization:` / `Bearer` prefixes, and wrapping quotes; localStorage wrappers fall back to in-memory values if storage is blocked.
  - `frontend/src/api.ts`: `checkConnection()` validates `/health` then authenticated `/api/v1/catalog/stats` with a supplied base URL/token and `notifyAuthError:false`; network failures become status `0` `ApiError` with `Cannot reach backend at...`; HTTP errors parse `detail`/`message`; global 401 emits `khdiamond:auth-error` except for `/health`.
  - `frontend/src/App.tsx`: listens for `AUTH_ERROR_EVENT`, clears the rejected token, and returns to Setup showing the actual backend error plus token-file hint.
  - `Setup.tsx` / `Settings.tsx`: test/validate connection before saving; clear 401 hints; save normalizes token and persists only after successful authentication.
  - `Overview.tsx`: explicit error state with Retry that reloads all dashboard requests.
- **CSS/layout fixes:** responsive sidebar/topbar, utility classes, and page styles are present in `frontend/src/styles.css` and components; TypeScript check and production build pass.

## Implemented vs Not Implemented

**Implemented:**

- Public TV catalog scan (`POST /api/v1/scan` with `scope=tvshows`), catalog browse/search/filter/stats/genres/scans, metadata fetch from a KhDiamond URL (`POST /api/v1/metadata/fetch`), media detail projection.
- Account enrollment/import with encrypted vault credentials, account list/detail/patch/delete/enable/disable, credentials update, batch verify, bulk status actions, single/batch library sync, sessions metadata, blocked-account list/unblock.
- Planner preview (movies/series selections with `missing_only`, `confirmed_only`, range/grouping, quality) and enqueue with bulk confirmation threshold 10.
- Persistent SQLite queue with attempts/events; worker start/status via API; pause/resume/cancel; SSE snapshot stream; download implementation using resolved HLS segments, resume manifests, FFmpeg concat attempt with raw-TS fallback, SHA-256 verification and `media_files` registration.
- Library listing, disk reconcile (optional checksums), diagnostics report, online DB backup.
- React dashboard pages: Setup, Overview, Catalog, MediaDetail, Accounts, Planner, Queue, Library, Diagnostics, Settings; queue polling and worker Start button; library reconcile; diagnostics backup.
- CLI (`kh`) with db, catalog, scan, metadata, enroll/sync/vault, plan, queue (incl. `recover`, `run --once`), library, diagnostics, API serve.

**Not implemented / incomplete:**

- Watch completed movies in the web app and fast direct file download: **only planned** in [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md). There is no stream/Range/download endpoint and no video player UI. Library/MediaDetail only display metadata and file paths.
- FFmpeg remux fix and repair of the two existing MPEG-TS-in-`.mp4` files.
- Automatic worker start after enqueue / API startup recovery.
- Episode/seasons ingestion for the 73 series (0 episodes), movie detail metadata (genres, cast, runtime, posters) for the 130 movies, and public movie scanning (0 results).
- Stream/download signed URL mechanism, LAN-safe serving, and related tests.

See [KNOWN_ISSUES.md](KNOWN_ISSUES.md) for evidence and impact.
