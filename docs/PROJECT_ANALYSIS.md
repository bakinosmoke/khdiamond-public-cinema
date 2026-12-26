# KhDiamond Public Cinema & Fast Downloader — Full Repository Analysis

## 1. Overview

**KhDiamond Public Cinema** (`khdiamon` v0.2.0) is a modular-monolith Python + FastAPI + React/TypeScript/Vite web application designed to run smoothly on **Android Termux**, Linux, and macOS.

- **Single-port delivery (`start_termux.sh`):** serves both the FastAPI REST/streaming API and the built React SPA on `0.0.0.0:8790` with automatic origin detection for phones/TVs on local Wi-Fi or Hotspot.
- **Public watching & fast downloading:** visitors land directly in the **Home & Watch** cinema interface with zero login wall.
- **Default shared account pool:** all owner-added enabled accounts in `data/khdiamond.db` + AES-256-GCM `data/vault.json` are reused server-side without ever exposing credentials, cookies, emails, or filesystem paths to public visitors.
- **Admin password lock (`1122`):** account mutations, bulk cleanup, catalog scans, metadata fetches, diagnostics, library reconciliation, and settings require unlocking via `POST /api/v1/auth/admin/unlock` (or an explicit `KHDIAMOND_API_TOKEN`).

---

## 2. Architecture Breakdown

| Layer | Path | Responsibility |
| --- | --- | --- |
| **Core Engine** | `src/khdiamon/core/engine.py` | Single modular-monolith container wiring DB, vault, session pool, services, and worker |
| **Storage & Vault** | `src/khdiamon/storage/` | SQLite (WAL mode, migrations `0001`–`0004`), repositories, and `EncryptedVault` (AES-256-GCM) |
| **Provider & Network** | `src/khdiamon/network.py`, `src/khdiamon/providers/khdiamond/` | DooPlay login/session handling, canonical URL validation, exact `#EXTINF` / `#EXT-X-DISCONTINUITY` HLS parsing |
| **Download Engine** | `src/khdiamon/download.py`, `src/khdiamon/core/downloader/worker.py` | Async parallel segment downloader, SHA-256 resume manifest, FFmpeg `-f mp4 -movflags +faststart` + `-bsf:a aac_adtstoasc` fallback |
| **FastAPI Backend** | `src/khdiamon/interfaces/api/` | Public watch/stream/download routes + admin-protected routes (`require_auth`) + single-port SPA static serving |
| **React Frontend** | `frontend/src/` | Cinema Home, Catalog, MediaDetail, Watch Player (`hls.js`), Ready Downloads, Admin Accounts/Planner/Queue/Diagnostics/Settings |
| **CLI & Launcher** | `src/khdiamon/cli/`, `start_termux.sh` | Unified `kh` CLI, Termux wake-lock launcher, lossless MP4 remux script (`scripts/remux_library_mp4.py`) |

---

## 3. Key Features Implemented & Verified

1. **Public Movie Access + Admin Password (`1122`) Lock**
   - Public endpoints: `/health`, `/api/v1/public/summary`, `/api/v1/auth/admin/status`, `/api/v1/catalog*`, `/api/v1/genres`, `/api/v1/media/{id}`, `/api/v1/library`, `/api/v1/media-files/{id}/stream`, `/api/v1/media-files/{id}/download`, `/api/v1/stream/media/{id}/*`, `/api/v1/public/prepare-download`, `/api/v1/public/jobs/{id}`.
   - Admin-protected endpoints: `/api/v1/accounts*`, `/api/v1/plan*`, `/api/v1/queue*`, `/api/v1/diagnostics*`, `POST /api/v1/scan`, `POST /api/v1/metadata/fetch`, `POST /api/v1/library/reconcile`.
   - Signed 24-hour admin tokens (`adm_...`) validated with constant-time HMAC comparison; `khdiamond-dev-token` fallback no longer bypasses the lock when no explicit API token is set.

2. **Bulk Remove Invalid / Needs Re-auth Accounts**
   - Endpoint: `POST /api/v1/accounts/remove-invalid` (supports `include_disabled`).
   - UI: Status filter tabs (`All`, `Valid`, `Needs Re-auth`, `Invalid`, `Disabled`), **Verify all**, **`Remove needs re-auth / invalid (N)`** button, and highlighted per-row **Re-auth** / **Remove** controls.
   - Fixed `account.email` `AttributeError` in `POST /api/v1/accounts/{id}/credentials` and `AccountService.verify_accounts_batch`.

3. **Cinema Watch Player & Dual Streaming**
   - **Local HTTP `206 Partial Content` Range streaming:** `1 MiB` chunked reads, zero RAM buffering, smart path relocation for moved Termux folders.
   - **Live Shared-Pool HLS Proxy:** exact per-segment `#EXTINF` durations, `#EXT-X-DISCONTINUITY` tags, thread-safe per-segment async proxying with retry, and server-side token hiding.
   - **Player UX:** `hls.js` + native Safari HLS, live quality switching (`1080p` / `720p` / `480p` / `360p`) preserving timestamp & speed, `0.75×`–`2×` playback speeds, `±10s` seek buttons, keyboard shortcuts (`Space`, `←/→`, `F`, `M`), and `localStorage` **Continue Watching** resume/start-over banner.

4. **Fast Downloads & FFmpeg Container Fix**
   - Explicit `-f mp4 -movflags +faststart` with `-bsf:a aac_adtstoasc` fallback prevents raw MPEG-TS bytes from being written into `.mp4` files.
   - `GET /api/v1/media-files/{id}/download` supports HTTP `206` Range resume/multi-connection downloads and RFC 5987 UTF-8 Khmer filenames.

---

## 4. Security Hygiene for GitHub

Excluded via `.gitignore` (never committed to Git):
- `data/` (`khdiamond.db`, `vault.json`, `.vault_master.key`)
- `.accounts/`, `accounts.txt`, `accounts.txt.bak`
- `config.ini` (replaced in repo with sanitized `config.ini.example`)
- `history.db`, `queue.json`, `*.db`, `*.key`, `.env*`
- `KhDiamond_Library/`, `downloads/`, `frontend/node_modules/`, `frontend/dist/`, `.venv/`

---

## 5. Verification Status

- **Backend tests:** `261 passed` (offline suite including `test_public_cinema_and_admin_lock.py` and `test_api_contract.py`).
- **Frontend build:** `npx tsc --noEmit && npm run build` passes cleanly (`dist/index.html` = 500 bytes).
- **Live browser QA:** Verified public home, catalog search/pagination, live HLS streaming across multiple movies, deep timeline seeking (`29:29`, `1:31:13`), quality switching with timestamp preservation, speed/reload preservation, keyboard shortcuts, Continue Watching resume/start-over, Ready Downloads Live Stream fallback, admin `1122` lock/unlock/re-lock, and `Re-auth -> Save` + bulk remove-invalid accounts with zero console/CORS/5xx errors.
