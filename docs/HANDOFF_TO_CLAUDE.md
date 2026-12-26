# Handoff to Claude

**Handoff date:** 2026-12-24
**Prepared by:** preceding OpenCode agent session
**Original source (preserved):** `~/projects/khdiamon-project-full` → `/data/data/com.termux/files/home/projects/khdiamon-project-full`
**Portable handoff copy:** `/storage/emulated/0/khdiamon-project-full`
**Previous destination copy (preserved as backup):** `/storage/emulated/0/khdiamon-project-full.backup-20261224T163355Z`

Read [CLAUDE.md](../CLAUDE.md) first for guardrails and operating instructions, then [PROJECT_STATUS.md](PROJECT_STATUS.md), [KNOWN_ISSUES.md](KNOWN_ISSUES.md), and [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md).

## 1. What Was Done

- Documented the complete project from source code, live runtime, OpenAPI, and a consistent SQLite snapshot: root `README.md`, root `CLAUDE.md`, and current guides under `docs/` (`PROJECT_STATUS.md`, `DEVELOPMENT_PLAN.md`, `ARCHITECTURE.md`, `API_REFERENCE.md`, `DATA_MODEL.md`, `PROJECT_FLOW.md`, `SETUP_AND_DEPLOYMENT.md`, `TESTING.md`, `KNOWN_ISSUES.md`, `HANDOFF_TO_CLAUDE.md`).
- Preserved legacy docs under `docs/` plus `CHANGELOG.md` and `VERIFICATION.md` unchanged; they contain stale historical claims and are marked as such in [KNOWN_ISSUES.md](KNOWN_ISSUES.md).
- Kept earlier auth-flow/CSS fixes and the clean rebuilt `frontend/dist` (500-byte `index.html`, assets `index-D_QNF-5k.css` 19,000 bytes and `index-FLUFq-af.js` 249,110 bytes; no injected diagnostic script/port 8793 reference).
- Inspected the existing `/storage/emulated/0/khdiamon-project-full` before touching it. It was an older partial backup: 165 files, 1,584,838 bytes; `data/khdiamond.db` was 348,160 bytes; `KhDiamond_Library/` was empty; `.venv` was 18 KB. It was renamed intact to `/storage/emulated/0/khdiamon-project-full.backup-20261224T163355Z` and retained; nothing was overwritten.
- Built the new copy in a hidden sibling staging directory on the same filesystem, verified it, then atomically renamed the old destination to the backup and the staging directory to `/storage/emulated/0/khdiamon-project-full`.
- Wrote this `HANDOFF_TO_CLAUDE.md` into both the source docs and the destination docs after the swap and verified the destination again.

## 2. Package Contents

After adding this file, the handoff copy contains 169 files (2,626,761,939 bytes: 2.5 GB media + project files). The copy before this file was 168 files / 2,626,750,699 bytes and included:

- Application source: `src/khdiamon/` (core engine, services, downloader, repositories, migrations, vault, diagnostics, providers, FastAPI API, CLI), root compatibility entry points `main.py`, `khdiamond_fetcher.py`.
- Tests and fixtures: `tests/` (15 test modules, HTML fixtures, `conftest.py`).
- Build/docs/tooling: `scripts/`, `docs/` (new + legacy), root docs, `pyproject.toml`, `config.ini`, `accounts.txt.example`, `.gitignore`, `frontend/` source, `frontend/package.json`, `frontend/package-lock.json`, `frontend/tsconfig*.json`, `frontend/vite.config.ts`, `frontend/vite.config.ts.bak`, `frontend/.gitignore`, and the clean built `frontend/dist/`.
- Runtime data/config:
  - `data/khdiamond.db` — consistent SQLite online backup snapshot (659,456 bytes; source raw WAL/SHM not copied), integrity `ok`, no FK violations, 20 application tables + `schema_migrations`, migrations `0001`–`0004`; row counts verified (203 media items = 130 movies + 73 series; 16 accounts; 49 sessions; 209 access mappings; 6 blocked accounts; 2 completed jobs; 2 attempts; 6 events; 2 verified media files; 73 series details/source records/posters; 5 scans; 0 episodes/seasons/movie details/people/genres/settings).
  - `data/vault.json` (20,546 bytes) and `data/.vault_master.key` (64 bytes) — copied byte-for-byte and hash-compared against source without printing contents or hashes.
  - `.accounts/accounts.json` (599 bytes), `config.ini` (296 bytes), `queue.json` (89 bytes) — copied byte-for-byte; treat as sensitive.
  - `history.db` — consistent snapshot (12,288 bytes; one `downloads` table, 0 rows; integrity `ok`); raw WAL/SHM not copied.
  - `downloads/` — empty directory preserved.
  - `KhDiamond_Library/Movies/` — both existing movies copied and verified against `media_files.sha256` / `file_size_bytes` (1,589,261,948 and 1,035,284,416 bytes; 2,624,546,364 bytes total). Both are `mpegts` despite `.mp4` names (see [KNOWN_ISSUES.md](KNOWN_ISSUES.md) KI-1). Empty `__state__` resume directories were excluded.

### Intentionally excluded (rebuild before running)

- `.venv/` (rebuild with `python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"`)
- `frontend/node_modules/` (rebuild with `npm ci`)
- `.pytest_cache/`, all `__pycache__/`, `*.pyc`, `src/khdiamon.egg-info/`
- Live/cached DB sidecars `data/khdiamond.db-wal`, `data/khdiamond.db-shm`, `history.db-wal`, `history.db-shm` (replaced by consistent snapshots)
- `KhDiamond_Library/**/__state__/`
- Stale destination files (retained only inside the timestamped backup above)

No symlinks exist in the copied tree (source symlinks were only inside excluded `.venv` and `frontend/node_modules`).

### Build/run on the copy

The portable copy is **cold** — no `.venv` or `node_modules` — and was not executed from `/storage/emulated/0`. Follow [SETUP_AND_DEPLOYMENT.md](SETUP_AND_DEPLOYMENT.md): rebuild Python/frontend deps, then start on unused ports (for example `--port 8790 --serve-frontend`) with:

```bash
export KHDIAMOND_API_TOKEN="$(tr -d '\r\n' < "$HOME/.config/khdiamond/api.token")"
```

Do not print or regenerate the token. Note the absolute-path caveat (KI-3) before running library reconciliation from the copy.

## 3. Verification Results

| Check | Result |
| --- | --- |
| Backend tests (source) | **254 passed, 1 warning in 20.60s** — `PYTHONPATH="src:$HOME/linkx-venv/lib/python3.14/site-packages" PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q -p no:cacheprovider`; warning is `StarletteDeprecationWarning` about httpx/TestClient |
| Frontend type check (source) | `npx tsc --noEmit` → passed (no output) |
| Frontend production build (source) | `npm run build` → passed; clean 500-byte `index.html`, CSS 19,000 bytes, JS 249,110 bytes |
| Source DB snapshot (consistent) | `PRAGMA integrity_check=ok`, `foreign_key_check=[]`, 4 migrations, row counts as above |
| Source runtime/API smoke (during handoff) | `/health` 200 `{"status":"ok","service":"khdiamond-vnext","version":"0.2.0"}`; `/` 200 JSON descriptor; `/openapi.json` 200, 30,022 bytes, 42 operations; missing/wrong token → 401 `Missing bearer token` / `Invalid API token`; valid token reads → 200 |
| Frontend preview (during handoff) | `http://127.0.0.1:4173/` → 200, clean 500-byte index and assets |
| Media inspection | Both `.mp4` files `ffprobe` `format_name=mpegts`, H.264+AAC; 1920x800 vs DB `1920x1080`; 1280x534 vs DB `1280x720` |
| Staging manifest | 168/168 files matched sizes and SHA-256 between copy-time source reads and staging read-back |
| Destination after swap | 168/168 manifest entries matched; then this `HANDOFF_TO_CLAUDE.md` added and verified in both trees |
| Sensitive file comparison | `vault.json`, `.vault_master.key`, `.accounts/accounts.json`, `config.ini` byte-identical between source and destination (sizes: 20,546 / 64 / 599 / 296); no contents or hashes printed |
| DB snapshot vs fresh source backup | Logical dump SHA-256 MATCH and byte SHA-256 MATCH; destination integrity `ok`, FK violations 0, expected counts confirmed; no residual sidecars |
| Library copy integrity | Both destination files match DB `file_size_bytes` and `sha256`; verified for Dune (1,589,261,948 bytes) and Apartment (1,035,284,416 bytes) |
| `frontend/dist` integrity | `index.html` 500 bytes; no `8793`/diagnostic injection; CSS 19,000 / JS 249,110 bytes |
| History DB | Destination `history.db` integrity `ok`, `downloads` table 0 rows |
| Documentation links | All relative Markdown links across root docs and `docs/` (current + preserved legacy) resolve; 0 broken |
| Token handling | Token at `~/.config/khdiamond/api.token` was neither copied into either tree nor printed, generated, replaced, or modified; only its existence/size outside the project was touched |
| Cold run of portable copy | **Not performed** — `.venv` and `frontend/node_modules` intentionally absent; runtime verification was on the preserved source tree with matching code/data snapshot |
| Live processes at final check | A harness restart stopped the previously running source backend/preview before staging. After the swap, the source services were restarted from `~/projects/khdiamon-project-full` and re-verified: backend `127.0.0.1:8791` (`/health` 200, root descriptor 200, authenticated stats/diagnostics/queue 200, missing/wrong token 401) and Vite preview `127.0.0.1:4173` (200, clean 500-byte index). The portable copy remains cold (no `.venv`/`node_modules`) and runs no service. |

## 4. Preservation Record

- Source tree `~/projects/khdiamon-project-full` remains in place; its database, vault/key, library, config, accounts, and legacy files were not reset or overwritten. Changes made to source during handoff were documentation files, plus the earlier auth/CSS fixes and clean `frontend/dist` rebuild described in [PROJECT_STATUS.md](PROJECT_STATUS.md).
- Existing `/storage/emulated/0/khdiamon-project-full` was preserved as `/storage/emulated/0/khdiamon-project-full.backup-20261224T163355Z` (165 files, 1,584,838 bytes; old DB 348,160 bytes; empty library). Do not delete it until the user approves.
- No Git repository was initialized; no commits/pushes were made.
- Legacy docs and `CHANGELOG.md`/`VERIFICATION.md` were not edited.

## 5. Critical Next Steps

1. Read [CLAUDE.md](../CLAUDE.md), [KNOWN_ISSUES.md](KNOWN_ISSUES.md), and [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md).
2. Confirm the existing token/backend without printing the token; rebuild `.venv`/`node_modules` if running from `/storage/emulated/0/khdiamon-project-full`.
3. Do **not** run library reconciliation from the portable copy until absolute DB paths are migrated (KI-3); do not reset/recreate `data/` or fabricate rows.
4. Execute P0 in [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md): fix FFmpeg output format + back up and remux the two MPEG-TS-in-`.mp4` files, and implement explicit worker startup/recovery.
5. Only then implement the requested watch/direct-download feature (P1): verified-file Range streaming/download, short-lived signed URLs (never master token in URLs), accessible `<video>`/Download UI, tests, and documentation.
6. Before any write/migration/repair, take a consistent online DB backup; remember API startup auto-migration does not create one (KI-7).

## 6. Known Gaps (Do Not Misrepresent)

- Watch completed movies / direct file download is **planned only**; no stream/Range/download endpoint or playback UI exists.
- Completed files are MPEG-TS payloads, not playable MP4s as-is.
- Worker does not auto-start; enqueue only creates `queued` rows; API startup does not recover interrupted jobs.
- Catalog lacks episodes/seasons and movie detail metadata; public movie scans discover 0 items.
- Full details and evidence are in [KNOWN_ISSUES.md](KNOWN_ISSUES.md).
