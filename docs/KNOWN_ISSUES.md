# Known Issues and Limitations

Verified from source, live runtime, database snapshot, and read-only file inspection on 2026-12-24. Legacy documents under `docs/` (and root `VERIFICATION.md`/`CHANGELOG.md`) are partly stale; this file and the other current handoff docs take precedence.

## Severity Summary

| ID | Severity | Issue |
| --- | --- | --- |
| KI-1 | **P0** | Completed `.mp4` files are raw MPEG-TS; FFmpeg concat fails on `.mp4.part` and is silently bypassed |
| KI-2 | **P0** | Download worker never auto-starts and API startup does not recover interrupted jobs |
| KI-3 | **P1** | Database stores absolute paths from the original source root; reconcile from a moved copy marks files missing |
| KI-4 | **P1** | Watch/download feature not implemented (no playback, Range streaming, or direct-download endpoint/UI) |
| KI-5 | **P1** | Catalog incomplete: 0 seasons/episodes for 73 series, 0 movie details, public movie scans discover 0 items |
| KI-6 | **P1** | CLI and API use different default library roots (`downloads` vs `KhDiamond_Library`) |
| KI-7 | **P2** | API startup auto-migration runs without a pre-migration backup directory |
| KI-8 | **P2** | Shared-storage FUSE permissions weaken POSIX 0600/0700 protection for secrets |
| KI-9 | **P2** | LAN/remote access is not configured or hardened by default |
| KI-10 | **P2** | API startup auto-migration + vault passphrase env hazards / legacy docs recommend generating a new token |
| KI-11 | **P3** | Test and release tooling gaps (`pytest` missing in `.venv`, `run_tests.sh`, `build_release.py` excludes `frontend/dist`) |
| KI-12 | **P3** | Current frontend auto-sends `confirm_bulk: true` for large plans; API bulk guard only applies to direct callers |

## KI-1 (P0) — Completed `.mp4` files are MPEG-TS because FFmpeg output format fails

**Evidence:**

- `src/khdiamon/download.py` (`download_episode`) sets `tmp_dest = dest.with_name(dest.name + ".part")` and invokes:
  `ffmpeg -y -hide_banner -loglevel error -f concat -safe 0 -i <concat.txt> -c copy <dest>.mp4.part`
  with **no `-f` output format**. FFmpeg cannot infer a muxer from `.part`, exits with `Unable to choose an output format` (observed in backend logs), and the broad `except Exception` logs a warning and concatenates raw `.ts` segments into the final `.mp4` path.
- `ffprobe` on both registered library files reports `format_name=mpegts` (H.264 + AAC), despite `.mp4` extensions and `container`/`quality` metadata in SQLite.
  - `KhDiamond_Library/Movies/Dune _ សង្គ្រាមភពខ្សាច់/Dune _ សង្គ្រាមភពខ្សាច់.mp4` — 1,589,261,948 bytes, actual video 1920x800, DB quality `1920x1080`.
  - `KhDiamond_Library/Movies/អាផាតមិនខ្មោចកាន់/អាផាតមិនខ្មោចកាន់.mp4` — 1,035,284,416 bytes, actual video 1280x534, DB quality `1280x720`.
- Both records remain `media_files.verification_status=verified` because verification checks non-empty/size/SHA-256/FFprobe dimensions, not container vs extension compatibility.

**Impact:** Browsers generally will not play raw MPEG-TS with an `.mp4` MIME type; any future watch page must not serve these files as-is. Quality labels overstate resolution. Future downloads repeat the defect.

**Mitigation / next step:** Follow [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) P0 #1: pass explicit `-f mp4` (or a valid temp filename) with `-movflags +faststart`, stop silently writing TS into `.mp4`, add tests with real `ffmpeg`/`ffprobe`, back up originals, remux both files losslessly (`-c copy`), verify with `ffprobe`, then update `media_files`.

## KI-2 (P0) — Worker is manual-only; no startup recovery

**Evidence:**

- `POST /api/v1/queue/run` (Queue page "Start worker") calls `engine.runner.start()`, spawning a daemon thread. `create_app()` lifespan creates `CoreEngine` but never starts `DownloadWorker` or calls `queue.recover_on_startup()`; `deps.ApiRuntime.worker`/`worker_thread` are unused.
- `POST /api/v1/plan/enqueue` only inserts `queued` jobs. `resume` likewise only sets `queued`.
- `recover_on_startup()` (resets `downloading`/`processing`/`verifying` to `queued` with `crash_recovery` event) is only invoked by CLI `kh queue recover` (`cmd_queue`).
- Current data: both historical jobs ended `completed`; queue has no active jobs. If a job were interrupted by API restart, it would remain in an in-flight state until manual recovery.

**Impact:** Users can enqueue and see nothing happen until they explicitly start the worker; interrupted jobs can remain stuck after restart.

**Mitigation / next step:** Click Start worker or call `POST /api/v1/queue/run`; run `.venv/bin/kh queue recover` after a crash (but do not run CLI and API workers concurrently against the same SQLite file). Wire startup recovery/auto-start in [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) P0 #2.

## KI-3 (P1) — Absolute source paths stored in SQLite (portability trap)

**Evidence:** `media_files.file_path` (2 rows) and `download_jobs.target_path` (2 rows) contain absolute paths under `/data/data/com.termux/files/home/projects/khdiamon-project-full/KhDiamond_Library/Movies/...` rather than paths relative to the app or portable copy.

**Impact:** Running `POST /api/v1/library/reconcile` (Library page "Reconcile") from `/storage/emulated/0/khdiamon-project-full` checks those original paths; if the source tree is absent/moved, both records become `missing`. Future features keyed on library files must handle relocation. Existing completed jobs reference source paths as well.

**Mitigation / next step:** Do not run reconcile from the portable copy until paths are migrated. A safe fix requires a consistent DB backup plus a deliberate user-approved migration (rewrite paths to the new root or, preferably, store library-relative paths going forward). Restoring files at the same absolute path also works. See P3 in [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md).

## KI-4 (P1) — Watch completed movies and direct download are not implemented

**Evidence:** Route modules contain only catalog/media/accounts/plan/queue/library/diagnostics/health/root endpoints (42 operations). `GET /api/v1/library` returns metadata only; `POST /api/v1/library/reconcile` updates verification status. `frontend/src/pages/Library.tsx` and `MediaDetail.tsx` have no `<video>`, Watch, stream, or Download action. No streaming/Range/signed-URL/file-serving code exists.

**Impact:** User-requested goal "watch completed movies in the web app and fast direct file download" is **not delivered**; only a prioritized plan exists in [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) P1.

**Mitigation / next step:** Complete P0 remux + worker fixes first, then implement verified-file streaming/download endpoints with HTTP Range, signed short-lived URL (never put the master bearer token in URLs), frontend Watch modal/Download button, and tests.

## KI-5 (P1) — Catalog metadata is incomplete

**Evidence (consistent DB snapshot):**

- `media_items`: 130 `MOVIE` (all `in_account_library`, from account library sync) + 73 `TV_SERIES` (`discovered`, from public TV scans).
- `seasons` = 0, `episodes` = 0; `series_details` = 73; `source_records` = 73 (TV only); `artwork` = 73 posters.
- `movie_details` = 0, `people` = 0, `genres` = 0, `media_genres` = 0. The 130 movies have `metadata_synced_at` set but only placeholder title/URL/state data.
- `catalog_scans`: 5 rows — all 3 `public_movies` scans discovered 0 items; both `public_tvshows` scans discovered 73.

**Impact:** Series planning/selection produces empty targets because there are no episodes. MediaDetail for movies is sparse (no synopsis/genres/cast/runtime/poster rows). Movie scanner needs investigation against current site markup; do not fabricate catalog rows.

**Next step:** P2 in [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md): offline fixture tests for `/movies/`, metadata enrichment for the 130 movies, episode/season fetch for series.

## KI-6 (P1) — CLI and API default library roots disagree

**Evidence:**

- API `create_app()` default library root is `<BASE_DIR>/KhDiamond_Library` unless `library_root`/`KHDIAMOND_LIBRARY_ROOT` (or aliases) overrides.
- CLI `_open_engine()` in `src/khdiamon/interfaces/cli/core_commands.py` reads `config.ini [general] output_dir`, currently `downloads`, giving `<BASE_DIR>/downloads` and ignoring `KHDIAMOND_LIBRARY_ROOT`.
- Existing library files and `media_files` are under `KhDiamond_Library`. `downloads/` is empty.

**Impact:** `kh plan ... --enqueue` computes/records target paths under `downloads/`; when the API worker later runs those jobs it honors the job's `target_path`, placing files outside the API library root. Mixed CLI/API use can split the library. `kh` vNext core commands write the same DB/vault as the API, so avoid concurrent processes.

**Mitigation / next step:** Use the API/UI planner consistently, or explicitly align `config.ini` `output_dir` with `KhDiamond_Library` (back up config first) and document the single source of truth. Fixing config precedence is a P3 cleanup item.

## KI-7 (P2) — API startup auto-migration does not take a pre-migration snapshot

**Evidence:** `create_app()` creates `CoreEngine(...)` with default `auto_migrate=True`; `CoreEngine` calls `run_migrations(self.db, backup_dir=None)`. `run_migrations` only creates `db_pre_migration_<version>_<UTC>.db` when `backup_dir` is supplied (as `kh db migrate` does with `data/backups`).

**Impact:** Current database has no pending migrations, so no immediate action. A future code update containing a new migration would apply it on API startup without an automatic pre-migration backup.

**Mitigation / next step:** Before running newer code with pending migrations, take an online backup (`kh db backup -o ...` or API backup endpoint) and/or run `.venv/bin/kh db migrate` first. Prefer a startup backup/injected `backup_dir` in a future fix.

## KI-8 (P2) — Shared storage weakens POSIX file protections

**Evidence:** The portable copy is on `/storage/emulated/0` (FUSE/shared storage). Source files use 0600/0700, but FUSE does not enforce the same POSIX mode semantics. It includes `data/.vault_master.key`, `data/vault.json`, `data/khdiamond.db`, `config.ini` (contains an account identifier in `[accounts] primary`), and `.accounts/accounts.json`.

**Impact:** Other apps with shared-storage access may read these files. The vault still protects passwords/cookies cryptographically, but the master key sits beside the vault in this package for operability; anyone reading both can decrypt entries.

**Mitigation:** Keep the folder private/local, do not publish/sync it, and do not weaken permissions further. Consider passphrase-based vault re-keying only as an explicit migration with user approval (do not set `KHDIAMON_VAULT_PASSPHRASE` casually; see KI-10). The API bearer token is **not** included in the package.

## KI-9 (P2) — LAN/remote access not hardened by default

**Evidence:** Services bind `127.0.0.1`. CORS defaults allow only `http://127.0.0.1`/`http://localhost` on ports 5173, 4173, 8790, 8000; `allow_credentials=False`. Token is stored in browser `localStorage` with in-memory fallback; there is one shared bearer token (no per-user auth).

**Impact:** Opening the UI from another device fails until bind address, `KHDIAMOND_CORS_ORIGINS`, and network exposure are changed. Exposing the API directly on a LAN without TLS/proxy protection risks token interception.

**Mitigation:** Keep localhost binding unless needed; for LAN use a TLS reverse proxy and exact CORS origin; never place the API token in URLs/logs. Future watch feature should use short-lived signed media URLs, not the master token.

## KI-10 (P2) — Vault passphrase env and stale docs that recommend generating a token

**Vault passphrase:** `EncryptedVault` uses `KHDIAMON_VAULT_PASSPHRASE` if set, otherwise `data/.vault_master.key`. The included vault is keyed to `.vault_master.key`; setting `KHDIAMON_VAULT_PASSPHRASE` would derive a different key and make existing vault entries fail authentication. Do not set it unless performing a deliberate vault re-key/migration with backups.

**Legacy docs hazard:** Existing legacy docs (`docs/OPERATIONS.md`, `docs/API_CONTRACT.md`, `docs/security.md`) contain outdated token instructions that generate a new token with `secrets.token_urlsafe(32)`, say `kh serve` prints a one-time token, or tell the operator to set a random 32+ byte secret. **Do not follow those instructions for this handoff.** The real token already exists at `~/.config/khdiamond/api.token`; never generate, replace, print, or document it. Current setup is in [SETUP_AND_DEPLOYMENT.md](SETUP_AND_DEPLOYMENT.md).

## KI-11 (P3) — Test and release tooling gaps

- Project `.venv` lacks `pytest`; tests passed only by exposing pytest 9.2.0 from `$HOME/linkx-venv/lib/python3.14/site-packages` on `PYTHONPATH` while running `.venv/bin/python`. Rebuilding with `pip install -e ".[dev]"` fixes this.
- `scripts/run_tests.sh` calls `python3 -m pytest` (system Python lacks pytest here). Use `.venv/bin/python -m pytest` (with dev extras or the PYTHONPATH workaround) instead.
- `scripts/build_release.py` includes `frontend/dist` in `ALLOWED_TOP_DIRS` but also lists `"dist"` in `FORBIDDEN_PARTS`, so `frontend/dist` files are filtered out of release archives. It also uses release name `khdiamond-premium-vnext-1.0.0-release` while package version is `0.2.0`. It was **not** run for this handoff (the handoff copy includes secrets/data deliberately, unlike that sanitized archive script).
- No frontend unit tests and no automated tests for watch/stream/Range features (not implemented).

## KI-12 (P3) — Frontend auto-confirms bulk plans

`POST /api/v1/plan/enqueue` requires `confirm_bulk=true` when ≥ 10 items are `ready`; direct API callers receive HTTP 400 otherwise. `frontend/src/api.ts` `enqueuePlan()` always sends `confirm_bulk: true`; the Planner page shows a bulk notice but has no separate confirmation prompt. Be aware before selecting/enqueuing large series batches.

## Expected Behaviors (Not Bugs)

- `GET /` on the live source backend returns a JSON descriptor rather than the SPA because that process was started without `--serve-frontend`; the UI is served separately by Vite preview at `127.0.0.1:4173`. With `--serve-frontend` and a built `frontend/dist`, `/` serves `index.html`.
- `kh` legacy top-level commands (`status`, `accounts`, `verify`, `history`, `download`, `diag`) target the older 0.2.0 stack (`accounts.txt`/`.accounts/`, `history.db`, legacy queue/fetcher), not the vNext vault/SQLite queue. `history.db` is retained and empty; `queue.json` is retained and not auto-imported (`kh db import-legacy-queue` is optional and non-destructive).
- The project is not a Git repository; `.gitignore` files are preserved for future use if the user chooses to initialize one.

## Stale Legacy Documents (Preserved Unchanged)

The following existed before handoff and are preserved for history; do not treat them as current:

- `VERIFICATION.md` — reports `210 passed` and says "No encrypted credential vault ... is implemented"; current run is 254 passed and `EncryptedVault` is implemented and used. See [TESTING.md](TESTING.md).
- `CHANGELOG.md` — heading `1.0.0-vnext` and "20-table SQLite schema ... (`0001`–`0003`)"; package version is `0.2.0` and migrations are `0001`–`0004` (including `blocked_accounts`).
- `docs/DATABASE_SCHEMA.md` — describes migrations `0001`–`0003`; missing `0004 blocked_accounts`. See [DATA_MODEL.md](DATA_MODEL.md).
- `docs/audit_report.html` — historical offline report with 210 passed.
- `docs/API_CONTRACT.md` — older contract (e.g., "`kh serve` prints a one-time bearer token to the console"; current command is `kh api serve` and token comes from env/runtime existing token file; older field/route details may be incomplete). See [API_REFERENCE.md](API_REFERENCE.md).
- `docs/OPERATIONS.md`, `docs/security.md` — outdated token-generation examples and deployment assumptions; follow current docs and [SETUP_AND_DEPLOYMENT.md](SETUP_AND_DEPLOYMENT.md).
- `docs/API_INDEPENDENT_CORE_TESTS.md`, `docs/CORE_ENGINE_ARCHITECTURE.md`, `docs/MIGRATION_GUIDE.md`, `docs/README.md` — historical phase/Windows-era documents; current architecture/flow are in [ARCHITECTURE.md](ARCHITECTURE.md) and [PROJECT_FLOW.md](PROJECT_FLOW.md).
