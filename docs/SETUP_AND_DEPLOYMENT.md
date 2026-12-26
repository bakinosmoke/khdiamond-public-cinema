# Setup and Deployment

This package is a **cold portable copy** of KhDiamond Premium vNext at `/storage/emulated/0/khdiamon-project-full`. The original working source tree remains at `~/projects/khdiamon-project-full`. `.venv`, `frontend/node_modules`, caches, and temporary files are intentionally excluded; rebuild them before running. Preserve all data files and never generate or replace the API token.

## 1. Requirements

| Component | Requirement | Verified source environment |
| --- | --- | --- |
| Python | `>=3.10` (`pyproject.toml`) | 3.14.11 in `.venv` |
| Node.js / npm | Vite 6 + React 18 build toolchain | Node v24.24.0, npm 12.2.3 |
| FFmpeg | `ffmpeg` and `ffprobe` on `PATH` | FFmpeg 9.1 |
| Storage | ~2.5 GB for existing library + room for downloads and snapshots | 36 GB free on `/storage/emulated/0` at handoff |
| SQLite | Python stdlib `sqlite3` (WAL, foreign keys) | included with Python |

Runtime Python dependencies (from `pyproject.toml`): `curl_cffi`, `fastapi`, `python-multipart`, `requests`, `beautifulsoup4`, `cryptography`, `uvicorn`. Dev extras: `pytest`, `pytest-asyncio`, `pytest-cov`.

## 2. Clean Rebuild From the Portable Copy

Run from the portable copy root:

```bash
cd /storage/emulated/0/khdiamon-project-full

# Python virtual environment (not shipped)
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/pip install -e ".[dev]"   # runtime + test dependencies; needs package index access
```

If `pip` cannot reach a package index, install from local caches/wheels, or point at an existing compatible site-packages directory. The original source environment worked around a `.venv` without `pytest` by adding pytest from a sibling venv to `PYTHONPATH`:

```bash
PYTHONPATH="src:$HOME/linkx-venv/lib/python3.14/site-packages" \
PYTHONDONTWRITEBYTECODE=1 \
.venv/bin/python -m pytest -q -p no:cacheprovider
```

That sibling venv is **not** part of this package and should not be assumed to exist elsewhere.

Frontend rebuild (dependencies not shipped):

```bash
cd /storage/emulated/0/khdiamon-project-full/frontend
npm ci                    # uses package-lock.json
npx tsc --noEmit
npm run build
```

Clean build verification output (observed on source):

- `frontend/dist/index.html`: 500 bytes, standard Vite HTML referencing hashed assets
- `frontend/dist/assets/index-FLUFq-af.js`: 249,110 bytes
- `frontend/dist/assets/index-D_QNF-5k.css`: 19,000 bytes

Asset hashes may change after source edits; always ensure `dist/index.html` does not contain injected diagnostic scripts (an earlier debugging build had a 5,031-byte index pointing at port 8793; the handoff copy contains the clean build).

## 3. Token and Secret Handling

- The real API bearer token lives **outside** the project at `~/.config/khdiamond/api.token` on this device.
- It is **not** included in this package. Never generate, replace, rotate, print, log, or document its value. Never paste it into docs, issue trackers, or chat.
- Load it into the environment without echoing it:

```bash
export KHDIAMOND_API_TOKEN="$(tr -d '\r\n' < "$HOME/.config/khdiamond/api.token")"
```

- `get_configured_token()` priority: runtime token passed to `create_app`/`--token` → `KHDIAMOND_API_TOKEN` → `KHDIAMON_API_TOKEN` → `KHD_API_TOKEN` → built-in development fallback (`khdiamond-dev-token`). Always supply the real token; never rely on the fallback.
- To test authentication in scripts, read the token file in Python and never print it or request headers.
- On another machine/device, the operator must supply their own token (for example via a private token file outside the project); do not create a new token for this package.
- Sensitive files included in this package for continuity: `data/vault.json`, `data/.vault_master.key`, `data/khdiamond.db`, `config.ini`, `.accounts/accounts.json`. Their contents must never be printed or published.

## 4. Running the Application

### Option A — Single-origin server (simplest)

From the portable copy root (use port 8790 to avoid the live source services on 8791/4173):

```bash
export KHDIAMOND_API_TOKEN="$(tr -d '\r\n' < "$HOME/.config/khdiamond/api.token")"
.venv/bin/kh api serve --host 127.0.0.1 --port 8790 --serve-frontend
```

- `--serve-frontend` serves `frontend/dist` for `/` and client-side routes, and mounts `/assets`; unknown `/api/*` and `/health` paths return 404, and path traversal outside `dist` is rejected.
- Open `http://127.0.0.1:8790`, set the UI API base URL to `http://127.0.0.1:8790`, and paste the token from `~/.config/khdiamond/api.token` in Setup.
- CLI defaults: `kh api serve` binds `127.0.0.1:8790` without SPA serving unless `--serve-frontend` is passed.

### Option B — Separate backend and Vite preview (current live source layout)

```bash
# Terminal 1 — backend on 8791
cd /storage/emulated/0/khdiamon-project-full
export KHDIAMOND_API_TOKEN="$(tr -d '\r\n' < "$HOME/.config/khdiamond/api.token")"
.venv/bin/kh api serve --host 127.0.0.1 --port 8791

# Terminal 2 — frontend preview on 4173
cd /storage/emulated/0/khdiamon-project-full/frontend
npm run preview -- --host 127.0.0.1 --port 4173 --strictPort
```

The frontend defaults its API base URL to `http://127.0.0.1:8791`, and the default CORS allowlist includes `http://127.0.0.1:4173` and `http://localhost:4173`. Without `--serve-frontend`, `GET /` on the backend returns the JSON descriptor `{"service":"khdiamond-vnext","version":"0.2.0","health":"/health","api_prefix":"/api/v1"}` instead of the SPA.

### Option C — CLI maintenance commands

```bash
cd /storage/emulated/0/khdiamon-project-full
.venv/bin/kh db status
.venv/bin/kh db backup -o "$TMPDIR/khdiamond-backup.db"
.venv/bin/kh queue list
.venv/bin/kh library list
.venv/bin/kh diag
```

Core CLI commands open the project DB/vault directly at `data/khdiamond.db` and `data/vault.json`. Do not run a CLI write command and an API worker against the same database concurrently; SQLite is single-process by design (the in-process lock does not coordinate processes).

## 5. Environment Variables

No `.env`/`.env.example` file is created. Configure via the shell/runtime.

| Variable | Used by | Purpose / default |
| --- | --- | --- |
| `KHDIAMOND_API_TOKEN` | API (`create_app`, `auth.py`) | Bearer token; highest env priority. Aliases checked in order: `KHDIAMON_API_TOKEN`, `KHD_API_TOKEN`. Fallback `khdiamond-dev-token` only when unset. |
| `KHDIAMOND_DB_PATH` | API (`create_app`) | SQLite DB override; alias `KHDIAMON_DB_PATH`. Default `<BASE_DIR>/data/khdiamond.db`. When set (or `db_path` argument passed), default vault path becomes `<db parent>/vault.json`. |
| `KHDIAMOND_LIBRARY_ROOT` | API (`create_app`) | Library root override; aliases `KHDIAMOND_DOWNLOAD_ROOT`, `KHDIAMON_LIBRARY_ROOT`. Default `<BASE_DIR>/KhDiamond_Library`. |
| `KHDIAMOND_CORS_ORIGINS` | API | Comma-separated CORS allowlist override. Default origins: `http://127.0.0.1:5173`, `http://localhost:5173`, `http://127.0.0.1:4173`, `http://localhost:4173`, `http://127.0.0.1:8790`, `http://localhost:8790`, `http://127.0.0.1:8000`, `http://localhost:8000`. Credentials disabled. |
| `KHDIAMON_HOME` | `khdiamon.__init__` | Overrides `BASE_DIR` (config, data, default paths). In a source checkout, `BASE_DIR` is the directory containing `pyproject.toml`; installed wheels fall back to user data dir. |
| `KHDIAMON_VAULT_PASSPHRASE` | `EncryptedVault` | Optional passphrase mode. **Do not set for this handoff:** the existing `vault.json` is keyed to `data/.vault_master.key`; setting a passphrase changes the master secret and breaks decryption of existing entries unless an explicit vault re-key migration is performed. |

CLI note: `_open_engine()` in `core_commands.py` resolves the library root from `config.ini [general] output_dir` (currently `downloads`) and ignores `KHDIAMOND_LIBRARY_ROOT`. The API uses the env/default `KhDiamond_Library` root. Existing library files live under `KhDiamond_Library`, so use the API or explicitly align this setting before mixing CLI planning/worker with API data (see [KNOWN_ISSUES.md](KNOWN_ISSUES.md)).

## 6. Configuration (`config.ini`)

- Loaded from `<BASE_DIR>/config.ini` by `khdiamon.config.load_config()`. Missing defaults are filled in; a corrupt file is copied to `config.ini.corrupt-<timestamp>` and left untouched.
- Sections: `[general]` (`output_dir=downloads`, `quality=720`, `accounts_file=accounts.txt`), `[network]` (`parallel_segments=8`, `retry_attempts=4`, `timeout_seconds=60`), `[behaviour]` (`skip_existing=yes`, `use_ffmpeg_concat=yes`, `keep_ts_after_merge=no`), `[ffmpeg]` (`enabled=yes`), `[accounts]` (`primary` set to an account identifier — treat `config.ini` as sensitive).
- Legacy `[telegram]` settings are intentionally dropped and no longer used.
- The API `WorkerConfig` defaults are fixed in code (`parallel=8`, `retries=4`, `timeout=60`, `use_ffmpeg_concat=True`, `keep_segments=False`, `min_free_mb=100`, `concurrency=1`); CLI `kh queue run` applies `[network]` values to parallel/retries/timeout. `config.ini` is not consulted for API library root or worker settings.

## 7. Data, Backup, and Restore

### Included data snapshot (source)

- `data/khdiamond.db` (WAL DB) copied into the handoff as a **consistent single-file SQLite snapshot** via the SQLite backup API; source WAL/SHM sidecars are not copied.
- `data/vault.json` (encrypted secrets) and `data/.vault_master.key` copied byte-for-byte (hash-verified, never printed).
- `history.db` legacy DB copied as a consistent snapshot (empty `downloads` table).
- `queue.json` legacy queue (not imported), `.accounts/accounts.json`, `config.ini`, `KhDiamond_Library/` (2 files, 2,624,546,364 bytes; empty `__state__` resume dirs excluded), `downloads/` (empty dir preserved), `frontend/dist` (clean build).

### Backup (before any migration, repair, or schema change)

1. Preferred CLI snapshot:
   ```bash
   .venv/bin/kh db backup -o "$TMPDIR/khdiamond-$(date -u +%Y%m%dT%H%M%SZ).db"
   ```
2. Or Python SQLite online backup API:
   ```python
   import sqlite3
   src = sqlite3.connect("data/khdiamond.db")
   dst = sqlite3.connect("/path/to/snapshot.db")
   src.backup(dst)
   dst.close(); src.close()
   ```
3. API/UI: `POST /api/v1/diagnostics/backup` (Diagnostics page "Backup DB") writes `data/backups/khdiamond-<UTC>.db`.
4. Also back up `data/vault.json` and `data/.vault_master.key` together whenever preserving credentials/sessions.

Never make a raw `cp` of a live WAL DB without its WAL, and never place a stale `-wal`/`-shm` next to a restored single-file snapshot.

### Restore

1. Stop the API server (and any CLI worker).
2. Preserve the current `data/khdiamond.db*`, `vault.json`, and key file in a timestamped backup directory.
3. Place the verified snapshot at `data/khdiamond.db`; remove stale `data/khdiamond.db-wal`/`-shm` (after backing them up) so SQLite starts from the snapshot.
4. Verify with `.venv/bin/kh db status` or `GET /api/v1/diagnostics` (`db_integrity_ok=true`, no pending migrations, no secret-column violations).

### Migrations

- Current DB is at migrations `0001`–`0004` with none pending.
- `kh db migrate` runs with `auto_migrate=False` and writes a pre-migration snapshot to `data/backups/db_pre_migration_<version>_<UTC>.db` before applying pending migrations.
- The API creates `CoreEngine(auto_migrate=True)` without a `backup_dir`, so **API startup may apply pending migrations without creating a snapshot**. Take an explicit online backup before running newer code with pending migrations, or run `kh db migrate` first.

## 8. Portability and Shared-Storage Caveats

- SQLite `media_files.file_path` and `download_jobs.target_path` contain absolute paths under the original source root `/data/data/com.termux/files/home/projects/khdiamon-project-full/...`. Running `POST /api/v1/library/reconcile` from the portable copy will mark both movies `missing` because those files are not at the stored paths. Plan a backed-up path migration before reconcile/download from the new root (see [KNOWN_ISSUES.md](KNOWN_ISSUES.md)).
- `/storage/emulated/0` is Android shared/FUSE storage: POSIX `0600`/`0700` modes are not enforced the same way as in Termux home. Files remain readable by apps with shared-storage access. Keep the folder local and never publish or sync it to an untrusted location.
- Legacy root `README.md`/docs wording refers to earlier locations/versions; the handoff docs are authoritative.
- The original source tree `~/projects/khdiamon-project-full` must remain preserved; work from the portable copy unless directed otherwise.

## 9. LAN / Remote Access

- Defaults bind `127.0.0.1` only and CORS permits localhost origins only. To open the UI from another device, you must bind a LAN interface, set `KHDIAMOND_CORS_ORIGINS` to the exact frontend origin, and protect traffic/auth (ideally a TLS reverse proxy). Do not bind `0.0.0.0` on untrusted networks, and never put the master bearer token in URLs or logs.
- `allow_credentials=False`; bearer token is stored in the browser's `localStorage` (in-memory fallback if blocked). Treat the browser profile as sensitive on shared devices.

## 10. Post-Start Smoke Checks (No Secrets Printed)

```bash
curl -sS http://127.0.0.1:8790/health
# {"status":"ok","service":"khdiamond-vnext","version":"0.2.0"}

# Authenticated read without echoing the token
.venv/bin/python - <<'PY'
import os, urllib.request, json
token = open(os.path.expanduser("~/.config/khdiamond/api.token"), encoding="utf-8").read().strip()
req = urllib.request.Request("http://127.0.0.1:8790/api/v1/catalog/stats", headers={"Authorization": f"Bearer {token}"})
with urllib.request.urlopen(req, timeout=10) as r:
    print(r.status, json.load(r))
PY
```

If the portable copy is started on 8790, check `http://127.0.0.1:8790/` too: with `--serve-frontend` it should return the 500-byte clean `index.html`; without it, the JSON descriptor. See [TESTING.md](TESTING.md) for full verification commands and [HANDOFF_TO_CLAUDE.md](HANDOFF_TO_CLAUDE.md) for copy verification and backup records.
