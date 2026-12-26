# Testing and Verification

Verification record for the 2026-12-24 handoff. Commands were run against the source environment before copying; destination copy checks are recorded in [HANDOFF_TO_CLAUDE.md](HANDOFF_TO_CLAUDE.md).

## 1. Summary of Results

| Check | Result | Notes |
| --- | --- | --- |
| Backend pytest suite | **254 passed, 1 warning in 20.60s** | Offline; warning is `StarletteDeprecationWarning` (Starlette `TestClient` vs `httpx`); exit code 0 |
| Frontend TypeScript check | **Passed** | `npx tsc --noEmit` produced no errors |
| Frontend production build | **Passed** | `npm run build`; clean `dist/index.html` 500 bytes, JS 249,110 bytes, CSS 19,000 bytes |
| Live backend health | **200** | `GET /health` → `{"status":"ok","service":"khdiamond-vnext","version":"0.2.0"}` |
| Live backend root | **200** | JSON service descriptor (started without `--serve-frontend`) |
| OpenAPI capture | **200** | 30,022 bytes, 42 operations |
| Auth boundary (source) | **Passed** | Missing token → 401 `Missing bearer token`; wrong token → 401 `Invalid API token`; valid token stats/diagnostics/queue/library/accounts → 200; `/health` unauthenticated |
| DB integrity (consistent snapshot) | **ok** | `PRAGMA integrity_check=ok`; `PRAGMA foreign_key_check=[]`; 20 user tables; 4 checksum-verified migrations; no pending |
| Secret-column audit | **0 violations** | From diagnostics/service policy on schema |
| Frontend preview | **200** | `http://127.0.0.1:4173/` served clean 500-byte `index.html`; assets loaded |
| ffprobe media inspection | **Confirmed defect** | Both `.mp4` library files report `format_name=mpegts`; H.264 + AAC |
| Copy/document verification | **Recorded in HANDOFF_TO_CLAUDE.md** | Source vs destination hashes, DB snapshot, vault/key hashes, library SHA-256, doc links |

## 2. Backend Tests

Exact command used (source environment):

```bash
cd ~/projects/khdiamon-project-full
PYTHONPATH="src:$HOME/linkx-venv/lib/python3.14/site-packages" \
PYTHONDONTWRITEBYTECODE=1 \
.venv/bin/python -m pytest -q -p no:cacheprovider
```

Result: `254 passed, 1 warning in 20.60s`.

Why the extra `PYTHONPATH`: the project `.venv` contains the runtime dependencies but not `pytest`; `pytest 9.2.0` was supplied from a sibling `linkx-venv` on this device. The sibling venv lacks the project runtime dependencies, so the project `.venv/bin/python` was kept as the interpreter. The proper fix on a rebuilt copy is `pip install -e ".[dev]"`; do not modify `pyproject.toml` just to run tests.

`scripts/run_tests.sh` runs `python3 -m pytest -q -p no:cacheprovider -p no:seleniumbase` from the repo root with `PYTHONDONTWRITEBYTECODE=1`, `PYTHONHASHSEED=0`, `KH_AUDIT_OFFLINE=1`. On this device system `python3` lacks pytest, so that script was **not** used successfully; use the command above (or rebuild `.venv` with dev extras first).

### Offline test design

- `tests/conftest.py` inserts in-process `curl_cffi` stubs into `sys.modules` before importing `khdiamon`; no test may authenticate to or download from the live site.
- Tests use `tmp_path` SQLite DBs/vaults/accounts and deterministic fake sessions.
- Test modules (15 files):
  - `tests/unit/`: catalog, core database/migrations, core models/repos, interactive CLI, network/download/FFmpeg, queue, security/accounts, util/accounts store, vault key regression.
  - `tests/integration/`: account CLI, API contract (health/auth boundary, catalog/media, accounts/plan/queue/library, SSE/backup/SPA fallback, bulk import/plan scope), CLI audit regressions, core services/CLI, provider workflow audit (vault persistence, library sync, strict stream resolution, worker workflow/retries/pause/recovery, live-markup fixtures, embed skipping).
  - `tests/regression/`: KhDiamond metadata/catalog fixtures (movie/series parsing, episode page, public tvshows scan/resume, debug redaction).
- Fixtures: `tests/fixtures/dooplay_movie_haikyu.html`, `tests/fixtures/dooplay_series_variants.html`.

### What the suite does not prove

- It does not validate live KhDiamond site markup, live login/entitlement, or CDN/player changes.
- Passing tests do not prove browser playback: both completed files are MPEG-TS (`format_name=mpegts`) and the FFmpeg `.mp4.part` fallback defect is still present.
- No tests exist for watch/streaming/Range/direct-download endpoints or signed media URLs because those endpoints are not implemented.
- No real multi-GB download was executed during this handoff; library files were inspected read-only with `ffprobe`.

## 3. Frontend Checks

```bash
cd ~/projects/khdiamon-project-full/frontend
npx tsc --noEmit
npm run build
```

Results:

- `npx tsc --noEmit`: exit 0, no diagnostics.
- `npm run build` (`tsc && vite build`): exit 0.
- `frontend/dist/index.html`: 500 bytes, standard Vite entry referencing `/assets/index-FLUFq-af.js` and `/assets/index-D_QNF-5k.css`.
- `frontend/dist/assets/index-FLUFq-af.js`: 249,110 bytes.
- `frontend/dist/assets/index-D_QNF-5k.css`: 19,000 bytes.
- Verified `dist/index.html` has no injected diagnostic script/port 8793 reference (an earlier debugging injection of 5,031 bytes was removed by rebuilding from clean `frontend/index.html`).
- Live Vite preview at `http://127.0.0.1:4173/` returned 200 and the same 500-byte index.

No frontend unit-test framework is configured; verification is TypeScript check, production build, and served-output inspection.

## 4. Database Verification

A consistent snapshot was taken using Python `sqlite3.Connection.backup()` to a temporary directory, leaving source data untouched. Checks on the snapshot:

```sql
PRAGMA integrity_check;       -- ok
PRAGMA foreign_key_check;     -- [] (no rows)
```

- 20 application tables + `schema_migrations`; 4 migrations applied (`0001` initial_catalog_and_media, `0002` accounts_sessions_and_access, `0003` queue_files_and_settings, `0004` blocked_accounts_denylist); none pending; checksums verified by the migration runner.
- Row counts: `media_items` 203 (130 `MOVIE` `in_account_library`, 73 `TV_SERIES` `discovered`), `movie_details` 0, `series_details` 73, `seasons` 0, `episodes` 0, `artwork` 73, `people` 0, `genres` 0, `media_genres` 0, `source_records` 73, `catalog_scans` 5, `accounts` 16 (all `valid`, enabled), `account_sessions` 49 (all `active`), `account_media_access` 209 (all `in_library`), `blocked_accounts` 6, `download_jobs` 2 (`completed`), `download_attempts` 2 (`succeeded`), `download_events` 6, `media_files` 2 (`verified`), `settings` 0.
- Legacy `history.db`: separate consistent snapshot, integrity `ok`, one `downloads` table with 0 rows.
- `data/vault.json` and `data/.vault_master.key` were **not** opened or printed during verification; existence and later hash comparison were checked only via file metadata/hashes.

Full schema and sensitivity notes are in [DATA_MODEL.md](DATA_MODEL.md).

## 5. API and Runtime Smoke Checks

Live source processes at handoff: backend PID 23555 on `127.0.0.1:8791`, Vite preview PID 23566 on `127.0.0.1:4173`.

- `GET http://127.0.0.1:8791/health` → 200, `{"status":"ok","service":"khdiamond-vnext","version":"0.2.0"}`.
- `GET http://127.0.0.1:8791/` → 200 JSON descriptor `{"service":"khdiamond-vnext","version":"0.2.0","health":"/health","api_prefix":"/api/v1"}`.
- `GET http://127.0.0.1:8791/openapi.json` → 200, 30,022 bytes, 42 operations; route counts: accounts 18, catalog 4, diagnostics 2, health 2, library 2, media 2 (detail + metadata/fetch), plan 2, queue 7, root 1.
- Auth smoke:
  - No `Authorization` header → 401 `{"detail":"Missing bearer token"}` with `WWW-Authenticate: Bearer`.
  - Wrong bearer token → 401 `{"detail":"Invalid API token"}`.
  - Valid token read from `~/.config/khdiamond/api.token` inside a script (never echoed): `GET /api/v1/catalog/stats`, `/api/v1/diagnostics`, `/api/v1/queue`, `/api/v1/library`, `/api/v1/accounts` returned 200.
- `/health` and `/api/v1/health` remain accessible without auth; all `/api/v1/*` data routes require bearer auth.
- Live diagnostics reported `db_integrity_ok=true`, no secret-column violations, ffmpeg/ffprobe available, library root writable, and row counts matching the snapshot above.

To re-run smoke checks on a rebuilt copy without printing the token:

```bash
.venv/bin/python - <<'PY'
import os, json, urllib.request, urllib.error
base = "http://127.0.0.1:8790"
token = open(os.path.expanduser("~/.config/khdiamond/api.token"), encoding="utf-8").read().strip()

def get(path, auth=True):
    headers = {"Authorization": f"Bearer {token}"} if auth else {}
    req = urllib.request.Request(base + path, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            print(path, r.status)
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        print(path, e.code, json.loads(e.read().decode()).get("detail"))
        return e.code, None

get("/health", auth=False)
get("/api/v1/health", auth=False)
get("/api/v1/catalog/stats")
get("/api/v1/diagnostics")
PY
```

## 6. Media Inspection (Read-Only)

Both files registered in `media_files` were probed with `ffprobe`:

| File (under `KhDiamond_Library/Movies/`) | Bytes | `format_name` | Streams | DB quality | Actual dimensions | Duration |
| --- | ---: | --- | --- | --- | --- | --- |
| `Dune _ សង្គ្រាមភពខ្សាច់/Dune _ សង្គ្រាមភពខ្សាច់.mp4` | 1,589,261,948 | `mpegts` | H.264 + AAC | `1920x1080` | 1920x800 | ~9,329.7 s |
| `អាផាតមិនខ្មោចកាន់/អាផាតមិនខ្មោចកាន់.mp4` | 1,035,284,416 | `mpegts` | H.264 + AAC | `1280x720` | 1280x534 | ~6,205.3 s |

DB `sha256` and `file_size_bytes` matched both files (rechecked during handoff copy). The `.mp4` extension/container mismatch is explained in [KNOWN_ISSUES.md](KNOWN_ISSUES.md) and is the top P0 item in [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md).

## 7. Commands to Repeat After Rebuilding the Portable Copy

```bash
cd /storage/emulated/0/khdiamon-project-full
# after: python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q -p no:cacheprovider

.venv/bin/kh db status                 # integrity OK, 0 pending, 0 secret columns

cd frontend
npm ci && npx tsc --noEmit && npm run build
```

A cold run from `/storage/emulated/0` (rebuilding `.venv`/`node_modules` there) was **not** performed during handoff; see [HANDOFF_TO_CLAUDE.md](HANDOFF_TO_CLAUDE.md) for what was and was not verified on the copy.
