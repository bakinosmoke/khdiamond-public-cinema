# Operations, Deployment, Backup & Recovery Guide

## Platform Installation

### Termux / Android (Priority 1)
```bash
pkg update && pkg upgrade -y
pkg install -y python ffmpeg git nodejs-lts
termux-setup-storage
cd ~/khdiamond-vnext
python -m pip install -e .
export KHDIAMOND_API_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
kh diag
kh api serve --host 127.0.0.1 --port 8790 --serve-frontend
```

### Linux & macOS
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
cd frontend && npm ci && npm run build && cd ..
KHDIAMOND_API_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')" \
  kh api serve --host 127.0.0.1 --port 8790 --serve-frontend
```

### Windows (PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
cd frontend; npm ci; npm run build; cd ..
$env:KHDIAMOND_API_TOKEN = (python -c "import secrets; print(secrets.token_urlsafe(32))")
kh api serve --host 127.0.0.1 --port 8790 --serve-frontend
```
*(Optional: install `ffmpeg` and `ffprobe` on `PATH` to enable remuxing and codec/duration probing; without them, file verification falls back to file-size + SHA-256 verification.)*

## Backup & Recovery
- **CLI Online Backup**:
  ```bash
  kh db backup -o ./backups/khdiamond-manual.db
  ```
- **API / Dashboard Online Backup**:
  Click **Backup DB** on the **Diagnostics** page or `POST /api/v1/diagnostics/backup` (saves a consistent SQLite snapshot in `data/backups/`).
- **Restore**:
  1. Stop `kh api serve` and any running `kh queue run` worker.
  2. Copy the desired backup `.db` file over `data/khdiamond.db`.
  3. Run `kh db status` and `kh library reconcile --checksums`.
- **Crash Recovery**:
  Run `kh queue recover` after an unexpected power loss or crash to return interrupted `downloading`/`processing` jobs cleanly back to `queued` with a `crash_recovery` audit event.

## Verification Status Disclosure
- **Verified (Automated Offline Fixtures + Real SQLite/Vault/FastAPI)**: 247+ automated tests covering migrations, repositories, encrypted session persistence across restarts, account library sync, strict 401/403 stream classification, planner/worker retries/pause/resume/cancel/recovery, FastAPI v1 contract, SSE events, SPA fallback, and all 17 CLI commands.
- **Verified Live (Read-Only Public, No Credentials)**: Public `/movies/` and `/tvshows/` catalog pagination and live movie + TV series metadata ingestion (including `.video-grid .video-card` episodes) against `khdiamond.net`.
- **Not Verified Live (Requires User-Owned Account)**: Live `dooplay_login` authentication, live `/my-account/` library DOM parsing, and live authenticated HLS downloads require enrolling an authorized user account.
