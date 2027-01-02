# KhDiamond Cinema v2.0 — Anonymous Khmer & 4K/HD Multi-Platform Streaming Web App + Telegram Download Bot

**KhDiamond Cinema v2.0** is a local-first, 100% anonymous **Khmer & International Cinema Web Application** featuring an **iOS 27 Liquid Glass UI**, multi-platform **KhDiamond + SabayFlix** catalog & streaming integration, a custom **in-video mini-icon 4K theater player**, high-speed **48 MiB prefetched HLS streaming**, **HTTP 206 Partial Content MP4 downloads**, a **crisp HiDPI WebP RAM + disk artwork engine**, a hidden `/admin` multi-platform account vault manager, and a zero-dependency **bilingual Telegram Download Bot**.

The production React bundle (`frontend/dist/`) is pre-built and included in the repository so **Node.js is NOT required on Android Termux** or lightweight servers—clone and launch in a single command.

---

## Table of Contents

1. [Key Features & Architecture](#1-key-features--architecture)
2. [Tutorial 1 — Android Termux (1-Command Setup & Wi-Fi TV/Phone Sharing)](#2-tutorial-1--android-termux-1-command-setup--wi-fi-tvphone-sharing)
3. [Tutorial 2 — macOS, Linux & Windows Setup](#3-tutorial-2--macos-linux--windows-setup)
4. [Tutorial 3 — Adding & Managing Accounts (`KhDiamond` + `SabayFlix`)](#4-tutorial-3--adding--managing-accounts-khdiamond--sabayflix)
5. [Tutorial 4 — Anonymous Download-Only Telegram Bot Setup](#5-tutorial-4--anonymous-download-only-telegram-bot-setup)
6. [Using the Web App & Custom 4K Theater Player](#6-using-the-web-app--custom-4k-theater-player)
7. [CLI (`kh`) Complete Command Reference](#7-cli-kh-complete-command-reference)
8. [Environment Variables & Configuration Reference](#8-environment-variables--configuration-reference)
9. [Security, Privacy & Anonymity Design](#9-security-privacy--anonymity-design)
10. [Project Structure](#10-project-structure)
11. [Frontend Development & Automated Testing (`281` Offline Tests)](#11-frontend-development--automated-testing-281-offline-tests)
12. [Troubleshooting & FAQ](#12-troubleshooting--faq)
13. [Deep-Dive Documentation (`docs/`)](#13-deep-dive-documentation-docs)

---

## 1. Key Features & Architecture

```mermaid
flowchart LR
    Viewer["Public Viewers\n(Phones, Tablets, Smart TVs, Desktop)"]
    TGBot["Telegram Users\n(Khmer / EN Download Bot)"]
    Admin["Owner / Admin\n(Unlinked /admin or CLI)"]

    subgraph Server["KhDiamond Cinema v2.0 (FastAPI + CoreEngine)"]
        SPA["iOS 27 Liquid Glass SPA\n(Pre-built frontend/dist)"]
        ArtCache["Opaque HiDPI WebP Artwork Engine\n(32 MiB RAM + 140 MiB Disk Cache)"]
        HLSProxy["4K/HD HLS Stream Proxy\n(48 MiB LRU + N+1/N+2 Prefetch)"]
        DLWorker["16-Segment Parallel MP4 Worker\n(+ HTTP 206 Range Server)"]
        Vault["AES-256-GCM + Scrypt Vault\n(data/vault.json · 0600)"]
        DB["SQLite WAL Catalog & Queue\n(data/khdiamond.db · Zero Secrets)"]
    end

    KH["KhDiamond Upstream\n(Movies & TV Series)"]
    SF["SabayFlix Upstream\n(Movies & TV Series)"]

    Viewer <-->|"Anonymous HTTPS/LAN\nZero Login · Zero Account Leaks"| SPA
    Viewer <-->|"Opaque /artwork/media/{id}"| ArtCache
    Viewer <-->|"4K/HD HLS & HTTP 206 MP4"| HLSProxy
    Viewer <-->|"Resume-Safe MP4"| DLWorker
    TGBot <-->|"Search & MP4 Download"| DLWorker
    Admin -->|"Password 1122 / Bearer Token"| Vault

    Vault --> HLSProxy
    Vault --> DLWorker
    DB <--> SPA
    DB <--> DLWorker
    ArtCache --> KH
    ArtCache --> SF
    HLSProxy --> KH
    HLSProxy --> SF
    DLWorker --> KH
    DLWorker --> SF
```

### Feature Highlights
- **100% Anonymous Public Experience:** Public visitors browse, stream in 4K/HD, and download full `.mp4` files with **zero ads, zero sign-ups, zero `/admin` buttons, zero shared-account counts/emails, zero raw server file paths, and zero upstream CDN domains** visible in `<img src>` or browser Network requests.
- **iOS 27 Liquid Glass UI & Mobile-First Ergonomics:**
  - Floating translucent glass top bar on desktop/tablet and fixed floating 5-tab bottom dock on mobile (`Home`, `Explore`, `Series`, `My List`, `Downloads`).
  - **3 Live Accent Themes:** `Cinema Gold`, `Crimson Noir`, and `iOS Sapphire`.
  - **Instant Bilingual Toggle (`ខ្មែរ` / `EN`):** Full Khmer & English UI with zero external Google Fonts network calls.
  - **Private Device Storage:** `My List` bookmarks and `Continue Watching` resume timestamps stay privately in the viewer's browser `localStorage`.
- **Multi-Platform Catalog (`KhDiamond` + `SabayFlix`):**
  - **Visual Identity:** KhDiamond movies & series display clean normal posters; SabayFlix titles display a tight compact **SabayFlix** SVG badge.
  - **Smart URL-Synced Explorer (`/catalog`):** Bidirectional URL sync across `All Cinema`, `Movies`, `Series`, `Instant HD`, `Platform` (`All` / `KhDiamond` / `SabayFlix`), `Genre`, `Release Year`, `Minimum Rating`, `Sort`, and live search—automatically clearing incompatible genres when switching between Movies and Series.
  - **Lazy Series Episode Hydration:** Opening a KhDiamond or SabayFlix TV series automatically fetches and caches seasons, episodes, cast, and genres on demand.
- **Custom In-Video Mini-Icon 4K Player (`CinemaPlayer`):**
  - Translucent auto-hiding HUD inside the video frame with mini-icon popovers for **Stream Quality (`Instant Local MP4`, `Auto`, `4K 2160p`, `2K 1440p`, `1080p`, `720p`, `480p`, `360p`)** and **Playback Speed (`0.5×` – `2.0×`)**.
  - Mobile touch lock, double-tap left/right `±10s` seek, `16:9` fit/fill crop toggle, ambient cinema glow, Picture-in-Picture (PiP), iOS/Android native fullscreen, and desktop hotkeys (`Space`/`K`, `F`, `M`, `←`/`→`, `↑`/`↓`).
- **Fast 4K Streaming & Parallel MP4 Download Engine:**
  - Persistent HTTP/2 connection pooling, **48 MiB in-memory LRU MPEG-TS segment cache** with async read-ahead prefetching (`N+1`, `N+2`), `~150ms` cached master-variant quality switching, and automatic multi-account failover.
  - `16`-segment parallel downloader with FFmpeg `-movflags +faststart` remuxing (plus zero-FFmpeg virtual VOD HLS playback over raw `188`-byte aligned local MPEG-TS files) and `HTTP 206 Partial Content` Range downloads (`Accept-Ranges: bytes`, UTF-8 Khmer filenames).
- **Crisp HiDPI WebP Artwork Cache (`/api/v1/artwork/media/{id}/{kind}`):**
  - Resizes raw `500 KB – 1.7 MB` origin posters/backdrops into razor-sharp `480px` / `640px` / `1280px` WebP (`q=86`), automatically upgrades low-res TMDB `w300` URLs to `w780`, and caches in **`32 MiB` RAM + `140 MiB` persistent disk cache** (`~1.7 ms` RAM / `~5 ms` disk hits, `ETag 304`).
- **Security & Anonymity Hardening:**
  - **AES-256-GCM + Scrypt** encrypted credential/session vault (`data/vault.json`, `0600` permissions); SQLite (`data/khdiamond.db`) stores **zero** passwords, cookies, or tokens.
  - Swagger `/docs`, `/redoc`, and `/openapi.json` are **disabled by default**; public endpoints redact `canonical_url`, `file_path`, and `artwork[].remote_url`; `/api/v1/catalog/scans` requires authentication; `POST /api/v1/auth/admin/unlock` enforces **per-IP brute-force rate limiting** (`5` failures / `5 min` -> `HTTP 429`); all responses include `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, and `X-Robots-Tag: noindex, nofollow`.

---

## 2. Tutorial 1 — Android Termux (1-Command Setup & Wi-Fi TV/Phone Sharing)

> Full beginner-to-advanced Android guide: [docs/TERMUX_FULL_TUTORIAL.md](docs/TERMUX_FULL_TUTORIAL.md)

### Step 1: Install Termux Prerequisites (First Time Only)
Install **Termux** from **F-Droid** (recommended over outdated Play Store builds), open Termux, and run:

```bash
pkg update -y && pkg upgrade -y
pkg install -y git python ffmpeg python-cryptography libjpeg-turbo zlib
```

*(Optional: install `python-pillow` via `pkg install -y python-pillow` if your Termux build prefers the precompiled Termux Pillow package.)*

### Step 2: Clone & Start with One Command
Works cleanly whether you clone inside Termux home (`~`) **or** Android shared storage (`/sdcard/Download`):

```bash
git clone https://github.com/bakinosmoke/khdiamond-public-cinema.git
cd khdiamond-public-cinema
bash start_termux.sh
```

What `start_termux.sh` does automatically:
1. Acquires `termux-wake-lock` so Android does not throttle streaming or background downloads when your screen turns off.
2. Detects `/sdcard` / `/storage/emulated/0` `noexec` mounts and automatically places the Python virtual environment in `~/.khdiamond-venv` (`--system-site-packages` on Termux so native `cryptography` / `Pillow` wheels work instantly).
3. Installs Python packages (`fastapi`, `uvicorn`, `requests`, `beautifulsoup4`, `cryptography`, plus optional `Pillow` and `curl_cffi`).
4. Auto-remuxes any legacy local files when `ffmpeg` is available and serves the pre-built UI + API on port `8790`.

### Step 3: Open & Watch on Your Phone or Entire Home Wi-Fi
When `start_termux.sh` starts, it prints your local and Wi-Fi URLs:

```text
============================================================
 KhDiamond Cinema (iOS 27 Glass + SabayFlix) is LIVE!
------------------------------------------------------------
 Public Web App : http://127.0.0.1:8790
 Wi-Fi / LAN    : http://192.168.1.50:8790
 Private Admin  : http://127.0.0.1:8790/admin
============================================================
```

- **On the same Android phone:** Open Chrome/Brave/Firefox to `http://127.0.0.1:8790`.
- **On other phones, iPhones, iPads, laptops, or Smart TVs on the same Wi-Fi / Hotspot:** Open `http://<Wi-Fi-LAN-IP>:8790` (for example `http://192.168.1.50:8790`).
- **Keep running in the background with `tmux`:**
  ```bash
  pkg install -y tmux
  tmux new -s cinema "bash start_termux.sh"
  # Detach anytime: Ctrl+B then D
  # Re-attach later: tmux attach -t cinema
  ```
- **Update to the latest GitHub release anytime:**
  ```bash
  cd ~/khdiamond-public-cinema
  git pull
  bash start_termux.sh
  ```

---

## 3. Tutorial 2 — macOS, Linux & Windows Setup

### Option A: 1-Command Launcher (macOS & Linux)
```bash
git clone https://github.com/bakinosmoke/khdiamond-public-cinema.git
cd khdiamond-public-cinema
bash start_termux.sh
```

### Option B: Manual Python Virtual Environment (macOS / Linux)
```bash
git clone https://github.com/bakinosmoke/khdiamond-public-cinema.git
cd khdiamond-public-cinema
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Start web app + API on port 8790
PYTHONPATH=src python3 -m khdiamon.cli.main api serve \
  --host 0.0.0.0 \
  --port 8790 \
  --serve-frontend
```

### Option C: Windows (PowerShell)
```powershell
git clone https://github.com/bakinosmoke/khdiamond-public-cinema.git
cd khdiamond-public-cinema
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

$env:PYTHONPATH = "src"
$env:KHDIAMOND_ADMIN_PASSWORD = "change-this-admin-password"
$env:KHDIAMOND_AUTO_WORKER = "1"
python -m khdiamon.cli.main api serve --host 0.0.0.0 --port 8790 --serve-frontend
```

---

## 4. Tutorial 3 — Adding & Managing Accounts (`KhDiamond` + `SabayFlix`)

> Detailed Admin & Bot guide: [docs/ADMIN_AND_TELEGRAM_BOT_GUIDE.md](docs/ADMIN_AND_TELEGRAM_BOT_GUIDE.md)

Public visitors **never** log in. Instead, as the server owner, you enroll one or more **KhDiamond** and/or **SabayFlix** accounts into the encrypted vault. All movies and series entitled to your active accounts automatically appear in the public catalog for instant streaming and MP4 downloading.

### Method A: Private Web Admin Portal (`/admin`)
There is intentionally **no link** to `/admin` anywhere in the public UI.
1. Navigate directly to `http://127.0.0.1:8790/admin`.
2. Enter your admin password (default: `1122` — override via `export KHDIAMOND_ADMIN_PASSWORD="your-strong-password"` before starting the server).
3. Select the platform tab at the top:
   - **KhDiamond** tab — for `khdiamond.net` accounts (`email` + `password`).
   - **SabayFlix** tab — for `sabayflix.net` accounts (`username` or `email` + `password`).
4. **Add Single Account** or **Bulk Paste Import** (one `email:password` or `username:password` per line):
   ```text
   account1@example.com:MyPassword123
   account2@example.com:OtherSecret456
   ```
5. Accounts are encrypted into `data/vault.json` (AES-256-GCM) and **auto-synced** immediately:
   - **Verify All:** Tests every enrolled account's session health.
   - **Sync All:** Refreshes movies, series, posters, genres, and cast across all enabled accounts.
   - **Remove Invalid:** Cleans up expired/invalid accounts in one click.
   - **Lock:** Clears your browser's admin token immediately when done.

### Method B: Command-Line Interface (`kh`)
```bash
# Enroll a KhDiamond account (prompts securely for password if omitted)
PYTHONPATH=src python3 -m khdiamon.cli.main enroll user@example.com --provider khdiamond --label "KH-Main"

# Enroll a SabayFlix account
PYTHONPATH=src python3 -m khdiamon.cli.main enroll my_sabay_user --provider sabayflix --label "SF-Main"

# List accounts (emails are masked; secrets never printed)
PYTHONPATH=src python3 -m khdiamon.cli.main account list

# Verify account sessions & sync accessible libraries into SQLite
PYTHONPATH=src python3 -m khdiamon.cli.main account test --all
PYTHONPATH=src python3 -m khdiamon.cli.main account sync --all
```

---

## 5. Tutorial 4 — Anonymous Download-Only Telegram Bot Setup

The built-in Telegram bot (`src/khdiamon/interfaces/telegram/bot.py`) uses **zero extra third-party bot libraries** (pure `requests` long-polling against the official Telegram Bot API) and shares the same `CoreEngine` & 16-segment parallel MP4 pipeline. It is strictly **download-only and 100% anonymous** (no admin commands, no account details).

### Step 1: Create a Telegram Bot Token
1. Open Telegram and message **[@BotFather](https://t.me/BotFather)**.
2. Send `/newbot`, choose a display name and `@username`, and copy the HTTP API token (`123456789:ABC...`).

### Step 2: Launch Web App + Telegram Bot Together
```bash
export KHDIAMOND_TELEGRAM_BOT_TOKEN="123456789:ABCdefGHIjklMNOpqrSTUvwxYZ"
# Recommended: set your LAN IP or public HTTPS tunnel URL so movies > 49 MiB get a 1-tap fast HTTP 206 MP4 button
export KHDIAMOND_PUBLIC_BASE_URL="http://192.168.1.50:8790"

bash start_termux.sh --bot
```

Or run the bot standalone in its own terminal:
```bash
export KHDIAMOND_TELEGRAM_BOT_TOKEN="123456789:ABCdefGHIjklMNOpqrSTUvwxYZ"
export KHDIAMOND_PUBLIC_BASE_URL="https://cinema.yourdomain.com"
PYTHONPATH=src python3 -m khdiamon.cli.main bot run
```

### How Users Use the Telegram Bot
- Send `/start` to open the interactive menu and switch between **English** and **ភាសាខ្មែរ (Khmer)** anytime.
- **Type any Khmer or English title** directly in chat (or tap **🎬 Latest Movies**, **⭐ Top Rated**, **⚡ Instant MP4**, **📺 TV Series**, or `/search <keyword>`).
- Select a title (and episode for TV series), then choose a download quality (**⚡ Instant MP4**, **⬇️ 4K / Best**, **⬇️ 1080p FHD**, **⬇️ 720p HD**, **⬇️ 480p SD**):
  - **Files `≤ 49 MiB`:** Uploaded directly into the Telegram chat as an `.mp4` document.
  - **Full-length HD/4K movies `> 49 MiB`:** Bot builds/caches the `.mp4` with live percentage updates (`⏳ Preparing… 64%`) and sends a **⬇️ Fast Download MP4** button pointing to your `KHDIAMOND_PUBLIC_BASE_URL` HTTP 206 Range endpoint for maximum-speed browser/ADM download.

---

## 6. Using the Web App & Custom 4K Theater Player

| Route | Purpose |
| :--- | :--- |
| `/` | **Cinema Home:** Rotating widescreen Hero Spotlight, Platform & Collection Hub pills (`SabayFlix`, `Instant MP4`, `Top Rated ★`, `Khmer Dubbed`, `TV & K-Drama`, `2026 Releases`), `Continue Watching`, `Instant Zero-Wait Movies`, `Top 10 Today`, `Featured Movies`, and `TV Series & Dramas`. |
| `/catalog` | **Explorer:** Filter & search across `All Cinema`, `Movies`, `Series`, and `Instant HD` by `Platform`, `Genre`, `Year`, `Rating`, and `Sort` with full URL query synchronization. |
| `/media/:id` | **Title Detail:** Crisp `2:3` HiDPI poster, widescreen backdrop, IMDb/TMDb ratings, Cast & Crew, Season/Episode selector (auto-hydrated on demand), quality-selectable `Download MP4`, and platform-matched `More Like This`. |
| `/watch/:id` | **4K Theater Stage:** Custom `CinemaPlayer` with mini-icon **Quality (`Auto`/`4K`..`360p`)** & **Speed (`0.5×`..`2×`)** popovers inside the video frame, resume prompt, episode switcher, and 1-click MP4 download. |
| `/watchlist` | **My List:** Device-local saved titles & `Continue Watching` progress (no login required). |
| `/library` | **Downloads:** Instant zero-wait cached `.mp4` movies ready for offline saving or immediate playback. |
| `/admin` | **Hidden Admin Manager:** Unlinked route protected by `KHDIAMOND_ADMIN_PASSWORD` + brute-force rate limiter for managing `KhDiamond` & `SabayFlix` accounts. |

### Video Player Keyboard & Touch Controls
- **Desktop Shortcuts:** `Space` / `K` Play/Pause · `F` Fullscreen · `M` Mute · `←` / `→` Seek `±10s` · `↑` / `↓` Volume.
- **Mobile Gestures:** Tap video to toggle Liquid Glass HUD · Double-tap left/right side to seek `±10s` · Tap **Lock icon** (`🔒`) to prevent accidental touches while watching on phones.

---

## 7. CLI (`kh`) Complete Command Reference

Invoke via `kh <command>` (after `pip install -e .`) or `PYTHONPATH=src python3 -m khdiamon.cli.main <command>`:

| Command | Description |
| :--- | :--- |
| `kh api serve --host 0.0.0.0 --port 8790 --serve-frontend` | Start the FastAPI backend + pre-built React SPA on one port. |
| `kh bot run [--public-url URL]` | Start the anonymous download-only Telegram bot. |
| `kh enroll <email_or_user> --provider <khdiamond\|sabayflix>` | Enroll an account into the AES-256-GCM vault (`--label` optional). |
| `kh account list` | List enrolled accounts with masked identifiers and health status. |
| `kh account test (--all \| <id>)` | Verify login/session validity against KhDiamond or SabayFlix. |
| `kh account sync (--all \| <id>)` | Sync entitled movies, series, episodes, and posters into SQLite. |
| `kh account enable <id>` / `disable <id>` / `remove <id>` | Enable, disable, or delete an enrolled account. |
| `kh catalog scan --movies \| --tvshows [--max-pages N]` | Scan public KhDiamond catalog pages into SQLite. |
| `kh catalog list [--type MOVIE\|TV_SERIES] [--query TEXT]` | Query local SQLite catalog from the terminal. |
| `kh catalog stats` | Print counts of movies, series, seasons, and episodes. |
| `kh metadata fetch <url>` / `kh metadata show <id>` | Fetch/ingest a detail page URL or inspect stored metadata. |
| `kh plan movies <id...> [--quality 1080]` | Build a dry-run download plan with automatic account assignment. |
| `kh plan series <id> [--season 1] [--range 1-5]` | Build an episode download plan for a TV series. |
| `kh queue add` / `list` / `run [--once]` | Enqueue downloads, inspect queue status, or run the download worker. |
| `kh queue pause` / `resume` / `cancel` / `retry` / `recover` | Control active/interrupted download jobs. |
| `kh library list` / `stats` / `reconcile [--checksums]` | List downloaded MP4s and verify on-disk integrity. |
| `kh db status` / `migrate` / `backup [-o path.db]` | Check SQLite schema migrations or create an online DB backup. |
| `kh diag [--json]` | Run full system, FFmpeg, library free-space, and zero-secret DB diagnostics. |

---

## 8. Environment Variables & Configuration Reference

See [.env.example](.env.example) for a ready-to-use template:

| Variable | Default | Description |
| :--- | :--- | :--- |
| `KHDIAMOND_HOST` | `0.0.0.0` (in `start_termux.sh`) | Bind address (`127.0.0.1` for local-only, `0.0.0.0` for Wi-Fi LAN). |
| `KHDIAMOND_PORT` | `8790` | HTTP port for both Web UI and REST API. |
| `KHDIAMOND_ADMIN_PASSWORD` | `1122` | Password for unlocking `/admin` (**change this on shared networks!**). |
| `KHDIAMOND_API_TOKEN` | `~/.config/khdiamond/api.token` | Optional static bearer token for CLI / automation scripts. |
| `KHDIAMON_VAULT_PASSPHRASE` | *(auto `.vault_master.key`)* | Optional passphrase to derive the Scrypt + AES-256-GCM vault key. |
| `KHDIAMOND_AUTO_WORKER` | `1` (in `start_termux.sh`) | Automatically start background MP4 download queue worker on boot. |
| `KHDIAMOND_PARALLEL_SEGMENTS` | `16` | Concurrent HLS segment workers per MP4 download (`1`–`32`). |
| `KHDIAMOND_LIBRARY_ROOT` | `./KhDiamond_Library` | Directory where downloaded `.mp4` movies & episodes are stored. |
| `KHDIAMOND_DB_PATH` | `./data/khdiamond.db` | Path to SQLite WAL database (`artwork_cache/` & `vault.json` live beside it). |
| `KHDIAMOND_CORS_ORIGINS` | *(localhost + RFC1918 LAN)* | Optional comma-separated list of allowed public HTTPS origins. |
| `KHDIAMOND_ENABLE_API_DOCS` | `0` | Keep `0` to hide `/docs`, `/redoc`, and `/openapi.json` (`1` enables for dev). |
| `KHDIAMOND_TELEGRAM_BOT_TOKEN` | *(unset)* | Telegram Bot token from `@BotFather` for `kh bot run` / `--bot`. |
| `KHDIAMOND_PUBLIC_BASE_URL` | *(unset)* | Base URL (`http://<LAN-IP>:8790` or tunnel) for `> 49 MiB` bot download links. |

---

## 9. Security, Privacy & Anonymity Design

> Full threat model & deployment checklist: [docs/SECURITY.md](docs/SECURITY.md)

1. **Zero Secrets in SQLite or Git:** Passwords, JWTs, and session cookies live exclusively inside `data/vault.json` encrypted with **AES-256-GCM + Scrypt** (`0600` permissions). `kh diag` audits SQLite columns to guarantee zero secret leakage.
2. **Opaque Anonymous Media & Artwork Proxy:** Browser `<img>` and backdrop requests route through `/api/v1/artwork/media/{media_id}/{poster|backdrop}?w=480`—upstream hosts (`khdiamond.net`, `sabayflix.net`, `sf-api.net`, `image.tmdb.org`) are never exposed in public DOM attributes or browser Network logs.
3. **Hidden API Surface & Redacted Public JSON:** `/docs`, `/redoc`, and `/openapi.json` are disabled by default; `/api/v1/catalog/scans` requires admin auth; unauthenticated public responses strip `canonical_url`, `files[].file_path`, and `artwork[].remote_url`.
4. **Brute-Force Protection & Hardened HTTP Headers:** `POST /api/v1/auth/admin/unlock` enforces constant-time `hmac.compare_digest` verification and per-IP rate limiting (`5` failed attempts / `5 minutes` -> `HTTP 429 Too Many Requests`). Every response sets `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Permissions-Policy`, and `X-Robots-Tag: noindex, nofollow`.

---

## 10. Project Structure

```text
khdiamond-public-cinema/
├── start_termux.sh                 # 1-command Android Termux / Linux / macOS launcher (--bot supported)
├── pyproject.toml                  # Python package metadata, dependencies & `kh` CLI entrypoint
├── .env.example                    # Documented environment variable template
├── config.ini.example              # Legacy CLI downloader config template
├── frontend/
│   ├── dist/                       # Pre-built production SPA bundle (no Node.js needed on Termux!)
│   └── src/
│       ├── components/             # CinemaPlayer (4K HUD), PosterImage, MediaCard, SabayFlixBadge, Layout
│       ├── pages/                  # Overview, Catalog, MediaDetail, Watch, Watchlist, Library, AdminPortal
│       ├── api.ts                  # Typed API client & opaque artwork URL builders
│       ├── i18n.tsx                # Instant Khmer (ខ្មែរ) / English dictionary & theme provider
│       ├── settings.ts             # Local device Watchlist, Continue Watching & admin session storage
│       └── styles.css              # iOS 27 Liquid Glass design system & responsive breakpoints
├── src/khdiamon/
│   ├── core/                       # CoreEngine, AES-256-GCM Vault, Account Pool, LibrarySync, Parallel Worker
│   ├── interfaces/
│   │   ├── api/                    # FastAPI app, artwork_cache (WebP RAM/Disk), streaming, catalog, auth
│   │   ├── cli/                    # `kh` command-line subcommands
│   │   └── telegram/               # Zero-dependency bilingual Telegram Download Bot
│   ├── providers/
│   │   ├── khdiamond/              # KhDiamond catalog, metadata, library & HLS stream resolver
│   │   └── sabayflix/              # SabayFlix authenticated API client, normalizer & HLS stream resolver
│   └── storage/                    # SQLite WAL migrations & repositories
├── scripts/
│   └── remux_library_mp4.py        # Automatic lossless MPEG-TS-to-MP4 (+faststart) library remuxer
├── docs/                           # Complete tutorials, architecture, streaming & security guides
└── tests/                          # 281 offline unit, integration & regression tests
```

*(Runtime folders `data/`, `KhDiamond_Library/`, `.venv/`, and `.accounts/` are created automatically at runtime and excluded by `.gitignore`.)*

---

## 11. Frontend Development & Automated Testing (`281` Offline Tests)

```bash
# 1. Run full offline backend test suite (281 tests, zero live network calls)
PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider

# 2. Run Ruff Python linter
python3 -m ruff check src tests

# 3. Validate Termux launcher shell syntax
bash -n start_termux.sh

# 4. Edit & rebuild React TypeScript frontend (only needed when modifying frontend/src/)
cd frontend
npm ci
npx tsc --noEmit
npm run build
```

---

## 12. Troubleshooting & FAQ

- **Termux `Permission denied` when running `./start_termux.sh` inside `/sdcard/Download`:**
  Android mounts `/sdcard` with `noexec`. Always run `bash start_termux.sh`—the script automatically creates the Python virtual environment inside `~/.khdiamond-venv` where executables are allowed.
- **No movies appear on the Home page after a fresh clone:**
  Public pages only display titles accessible to your enrolled accounts (or MP4s already in `KhDiamond_Library/`). Open `http://127.0.0.1:8790/admin`, unlock with `1122`, and add at least one **KhDiamond** or **SabayFlix** account.
- **`429 Too Many Requests` when unlocking `/admin`:**
  Brute-force protection temporarily blocks an IP for 5 minutes after 5 wrong password attempts. Wait 5 minutes (or restart the server) and enter the configured `KHDIAMOND_ADMIN_PASSWORD`.
- **Downloaded MP4 seeks slowly without FFmpeg:**
  Install `ffmpeg` (`pkg install -y ffmpeg` on Termux, `brew install ffmpeg` on macOS, `apt install ffmpeg` on Ubuntu) and re-run `bash start_termux.sh`—`scripts/remux_library_mp4.py` automatically remuxes raw streams into fast-seek `+faststart` MP4 containers.

---

## 13. Deep-Dive Documentation (`docs/`)

- **[docs/README.md](docs/README.md)** — Documentation index & navigation guide.
- **[docs/HOW_TO_BUILD_IT.md](docs/HOW_TO_BUILD_IT.md)** — How the entire project was designed & built, plus how to add new streaming platforms, themes, and features.
- **[docs/TERMUX_FULL_TUTORIAL.md](docs/TERMUX_FULL_TUTORIAL.md)** — Complete step-by-step Android Termux installation, Wi-Fi TV/phone streaming, `tmux` backgrounding & maintenance tutorial.
- **[docs/ADMIN_AND_TELEGRAM_BOT_GUIDE.md](docs/ADMIN_AND_TELEGRAM_BOT_GUIDE.md)** — Multi-platform (`KhDiamond` + `SabayFlix`) account management & Telegram Download Bot guide.
- **[docs/STREAMING_AND_TERMUX_GUIDE.md](docs/STREAMING_AND_TERMUX_GUIDE.md)** — 4K HLS segment prefetching, ~150ms quality switching, HiDPI WebP artwork cache & HTTP 206 Range architecture.
- **[docs/SECURITY.md](docs/SECURITY.md)** — AES-256-GCM vault, zero-secret SQLite invariant, opaque artwork proxy, hidden OpenAPI & production hardening checklist.
- **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** & **[docs/DATABASE_SCHEMA.md](docs/DATABASE_SCHEMA.md)** — CoreEngine layers & SQLite WAL schema reference.
