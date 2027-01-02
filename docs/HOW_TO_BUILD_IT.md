# How It Works & How to Build / Customize It — KhDiamond Cinema v2.0

This guide explains **how KhDiamond Cinema v2.0 is architected from scratch**, why each technical choice was made, and how to customize or extend it with your own streaming platforms, themes, languages, player controls, or bot features.

---

## 1. Design Philosophy & Stack Choices

| Layer | Technology | Why It Was Chosen |
| :--- | :--- | :--- |
| **Backend API & Proxy** | Python 3.10+, FastAPI, Uvicorn | Async HLS segment proxying, easy deployment on Android Termux, built-in `CoreEngine` sharing across Web, CLI, and Telegram Bot. |
| **Database** | SQLite 3 (WAL mode) | Zero external DB server needed; portable single file (`data/khdiamond.db`), fast concurrent reads while background downloads write progress. |
| **Credential Vault** | `cryptography` (AES-256-GCM + Scrypt) | Stores account passwords/cookies separately from SQLite (`data/vault.json`, `0600` permissions) with random 96-bit nonces and authenticated AAD. |
| **Artwork Engine** | `Pillow` WebP + RAM/Disk LRU | Compresses raw `200 KB–1.7 MB` posters into sharp `480px`/`640px`/`1280px` WebP (`q=86`), hides upstream CDNs behind opaque `/api/v1/artwork/media/{id}/{kind}` URLs. |
| **Frontend UI** | React 18, TypeScript, Vite 6 | Fast SPA bundled into static `frontend/dist/` so **Node.js is not required on Termux**. |
| **Video Playback** | `hls.js` + Native HTML5 `<video>` | Plays both `HTTP 206` MP4 files and proxied 4K/HD HLS `.m3u8` playlists on Android Chrome, desktop browsers, and iOS Safari. |
| **Telegram Bot** | Pure `requests` (zero extra deps) | Long-polls the official Telegram Bot HTTP API directly inside the same codebase (`kh bot run` / `start_termux.sh --bot`). |

---

## 2. How to Build It From Scratch (Step-by-Step Blueprint)

### Step 1 — Set Up the Core Storage & Encrypted Vault
- Define schema migrations in `src/khdiamon/storage/migrations.py` (`media_items`, `movie_details`, `series_details`, `seasons`, `episodes`, `artwork`, `genres`, `media_genres`, `people`, `accounts`, `account_media_access`, `download_jobs`, `media_files`).
- Enforce the **zero-secret SQLite invariant**: `accounts` holds only `provider`, `label`, `email_masked`, `identifier_hash`, and `vault_ref`.
- Store all secrets in `data/vault.json` encrypted with Scrypt-derived AES-256-GCM keys (`src/khdiamon/core/vault/`).

### Step 2 — Wire Multi-Platform Providers (`KhDiamond` & `SabayFlix`)
- Keep each platform isolated inside `src/khdiamon/providers/<provider_name>/`.
- Every provider implements:
  1. **Login / session health check** (returns `VALID` or raises `AuthenticationError`).
  2. **Catalog / library sync** (normalizes titles, Khmer/English names, year, rating, synopsis, genres, cast, poster/backdrop URLs, and seasons/episodes into `MediaItem`).
  3. **HLS stream resolution** (returns variant qualities + segment URLs + required headers; fails closed on HTTP `401`/`403`).
- `LibrarySyncService` (`src/khdiamon/core/accounts/library_sync.py`) records `AccessState.IN_LIBRARY` rows so public endpoints only expose entitled or locally cached titles.

### Step 3 — Build the Anonymous Fast Streaming & Download Proxy
- **Opaque Artwork Proxy (`src/khdiamon/interfaces/api/artwork_cache.py` + `streaming.py`):**
  - Resolves `GET /api/v1/artwork/media/{media_id}/{poster|backdrop}?w=480` server-side so upstream CDN URLs never leak to the browser.
  - Uses a shared keep-alive `requests.Session` pool (falling back to `curl_cffi` only on blocks), bucketed WebP resizing, TMDB `w300 -> w780` upscaling, `32 MiB` RAM LRU, `140 MiB` persistent disk cache, and `ETag 304`.
- **Fast 4K/HD HLS Proxy (`src/khdiamon/interfaces/api/routes/streaming.py`):**
  - Maps raw HLS resolutions (including cinemascope crops like `3840x1606`) to canonical tiers (`2160`, `1440`, `1080`, `720`, `480`, `360`).
  - Caches master variants for 15 minutes (`~150ms` quality switches).
  - Caches MPEG-TS segments in a `48 MiB` RAM LRU cache and asynchronously prefetches segments `N+1` and `N+2`.
- **16-Segment Parallel MP4 Downloader (`src/khdiamon/core/downloader/worker.py`):**
  - Downloads segments concurrently, merges via FFmpeg (`-c copy -movflags +faststart`), verifies integrity, and serves full `HTTP 206 Partial Content` downloads.

### Step 4 — Lock Down API Security & Anonymity
- In `src/khdiamon/interfaces/api/app.py`:
  - Disable `/docs`, `/redoc`, and `/openapi.json` unless `KHDIAMOND_ENABLE_API_DOCS=1`.
  - Add middleware injecting `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, and `X-Robots-Tag: noindex, nofollow`.
  - Return `Cache-Control: no-cache, must-revalidate` on `index.html` so returning users always load the newest JS/CSS bundle.
- In `src/khdiamon/interfaces/api/routes/auth.py`:
  - Verify admin passwords with `hmac.compare_digest` and rate-limit `POST /api/v1/auth/admin/unlock` (`5` failures / `5 min` -> `HTTP 429`).
- In `catalog.py`, `media.py`, and `library.py`:
  - Redact `canonical_url`, `file_path`, and `artwork[].remote_url` for unauthenticated public requests.
  - Protect `/api/v1/catalog/scans` and all account/queue/diagnostic routes behind `require_auth`.

### Step 5 — Build the iOS 27 Liquid Glass Frontend (`frontend/src/`)
- **Design Tokens (`frontend/src/styles.css`):** CSS custom properties drive all 3 live themes (`html[data-theme='gold' | 'crimson' | 'sapphire']`), frosted translucent surfaces (`backdrop-filter: blur(24px) saturate(180%)`), floating desktop pill navbar, and fixed 5-tab mobile bottom dock.
- **Crisp Posters (`frontend/src/components/PosterImage.tsx`):** Loads opaque `/api/v1/artwork/media/{id}/{kind}?w=...` WebP URLs with zero blur filters, shimmer loading state, synchronous slide-transition reset, and a jewel-toned typographic fallback if unreachable.
- **Custom 4K Player (`frontend/src/components/CinemaPlayer.tsx`):** Renders auto-hiding translucent mini-icon popovers directly inside the video frame (`Quality`, `Speed`, `Lock`, `Fit/Fill`, `Ambient Glow`, `PiP`, `Fullscreen`) plus double-tap `±10s` seek.
- **Bilingual Khmer/English (`frontend/src/i18n.tsx`):** React context persisting language, theme, and local `My List` bookmarks inside browser `localStorage`.

### Step 6 — Add the Zero-Dependency Telegram Bot (`src/khdiamon/interfaces/telegram/bot.py`)
- Uses standard `requests` long-polling (`getUpdates`) with Khmer & English inline keyboards.
- Reuses `CoreEngine` directly to search SQLite and enqueue MP4 downloads.
- Uploads files `≤ 49 MiB` directly via `sendDocument`, and sends a direct `HTTP 206` download button for larger HD/4K movies.

---

## 3. How to Customize & Extend

### Add a Third Streaming Platform Provider
1. Create `src/khdiamon/providers/myprovider/` with `client.py` (HTTPS allow-list, login, catalog fetch, HLS resolver, normalizer).
2. Add a small SVG badge component in `frontend/src/components/MyProviderBadge.tsx` and render it on matching `source_site` cards in `MediaCard.tsx`.
3. Add a platform tab in `frontend/src/pages/AdminPortal.tsx` and `<option>` in `frontend/src/pages/Catalog.tsx`.
4. Add unit + integration tests under `tests/integration/`.

### Add a Custom Accent Theme
1. Add an `html[data-theme='emerald'] { --primary: ...; }` block in `frontend/src/styles.css`.
2. Add the option to `THEMES` in `frontend/src/components/Layout.tsx` and `CinemaTheme` in `frontend/src/settings.ts`.

### Rebuild `frontend/dist` & Verify Everything
```bash
cd frontend && npm ci --no-audit --no-fund && npx tsc --noEmit && npm run build && cd ..
python3 -m ruff check src tests
bash -n start_termux.sh
PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider
```

Commit the rebuilt `frontend/dist/` so Termux users never need Node.js installed.
