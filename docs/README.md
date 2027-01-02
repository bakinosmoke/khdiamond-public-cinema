# KhDiamond Cinema v2.0 — Documentation Index

Start with the repository root **[README.md](../README.md)** for quick start commands and an overview of every subsystem. Use the focused guides below for step-by-step tutorials and architectural references:

## Step-by-Step Tutorials & Operations
- **[HOW_TO_BUILD_IT.md](HOW_TO_BUILD_IT.md)** — How KhDiamond Cinema v2.0 was built from scratch (stack choices, vault, multi-platform providers, opaque WebP cache, 4K player, Liquid Glass UI, Telegram bot) and how to customize/extend it.
- **[TERMUX_FULL_TUTORIAL.md](TERMUX_FULL_TUTORIAL.md)** — Complete Android Termux guide: F-Droid setup, 1-command launcher (`bash start_termux.sh`), running from `~` or `/sdcard/Download`, wake-lock, sharing to Smart TVs/iPhones/tablets over Wi-Fi or Hotspot, running 24/7 in `tmux`, updating via `git pull`, and troubleshooting.
- **[ADMIN_AND_TELEGRAM_BOT_GUIDE.md](ADMIN_AND_TELEGRAM_BOT_GUIDE.md)** — Managing **KhDiamond** and **SabayFlix** accounts via the hidden `/admin` web portal or `kh` CLI, changing `KHDIAMOND_ADMIN_PASSWORD`, and running the bilingual **Telegram Download Bot** (`@BotFather` setup, `bash start_termux.sh --bot`, and large `> 49 MiB` HTTP 206 download links).
- **[OPERATIONS.md](OPERATIONS.md)** — Cross-platform deployment, online SQLite backups (`kh db backup`), library disk reconciliation (`kh library reconcile`), and crash recovery (`kh queue recover`).

## Architecture, Streaming & Security References
- **[STREAMING_AND_TERMUX_GUIDE.md](STREAMING_AND_TERMUX_GUIDE.md)** — 4K/HD HLS proxy, `48 MiB` in-memory LRU MPEG-TS segment cache with `N+1`/`N+2` read-ahead prefetching, `~150ms` cached master-variant quality switching, crisp HiDPI WebP RAM + disk artwork cache, and `HTTP 206 Partial Content` MP4 downloads.
- **[SECURITY.md](SECURITY.md)** — AES-256-GCM + Scrypt credential vault, zero-secret SQLite invariant, opaque anonymous artwork proxy (`/api/v1/artwork/media/{id}/{kind}`), hidden OpenAPI/Swagger, public JSON redaction, per-IP brute-force unlock rate limiter, and HTTP security headers.
- **[ARCHITECTURE.md](ARCHITECTURE.md)** & **[CORE_ENGINE_ARCHITECTURE.md](CORE_ENGINE_ARCHITECTURE.md)** — Layered `CoreEngine` service boundaries (FastAPI, CLI, Telegram Bot, Account Pool, Queue Worker, Providers).
- **[DATABASE_SCHEMA.md](DATABASE_SCHEMA.md)** & **[DATA_MODEL.md](DATA_MODEL.md)** — SQLite WAL tables, migrations (`0001`–`0005`, including multi-platform `accounts.provider`), and domain models.
- **[API_CONTRACT.md](API_CONTRACT.md)** & **[API_REFERENCE.md](API_REFERENCE.md)** — REST `/api/v1` endpoint reference for public cinema playback, artwork caching, and admin-authenticated operations.
- **[TESTING.md](TESTING.md)** — Running and extending the `281` offline unit, integration, and regression tests.
