# Changelog

## 1.0.0-vnext (2026-11-24)

### Added
- **Canonical Core Engine**: 18 domain models, 20-table SQLite schema with checksum-verified migrations (`0001`–`0003`), 6 repositories, and 10 framework-independent Core Services.
- **KhDiamond Metadata Provider**: Modular `src/khdiamon/providers/khdiamond/` (`selectors`, `movie_parser`, `series_parser`, `episode_parser`, `client`, `library`) supporting multi-paragraph Khmer/English synopses, separate KhDiamond/IMDb/TMDb ratings, A/B episode variants, Specials/OVAs, and live `.video-grid .video-card` TV series markup.
- **Encrypted Vault & Reusable `SessionPool`**: AES-256-GCM + Scrypt encryption at rest for credentials and session cookies with automatic session restore/validation across application restarts.
- **FastAPI Backend (`/api/v1`) & `kh api serve`**: Full local bearer-authenticated API covering health, diagnostics, online DB backup, catalog, genres, metadata fetch, scans, accounts, planner, queue, SSE `/api/v1/events`, library reconciliation, and optional SPA serving (`--serve-frontend`).
- **React + TypeScript Dashboard (`frontend/`)**: Complete responsive dashboard (`Setup`, `Overview`, `Catalog`, `MediaDetail`, `Accounts`, `Planner`, `Queue`, `Library`, `Diagnostics`, `Settings`) compiling with zero TypeScript errors.
- **Sanitized Release Packager (`scripts/build_release.py`)**: Allowlist-driven release archive generator with SHA-256 verification.

### Fixed
- Repaired `khdiamond_fetcher.py` synopsis truncation (`[` stop marker and `< 25` char filter bugs) and excluded header 20-genre mega-menu noise.
- Fixed unreachable `kh api` CLI dispatch, `CoreEngine`/`_open_engine` `vault_path` resolution, and CLI error handling/email masking.
- Fixed `DownloadAttempt` finalization on completion/failure, strict 401/403/wallet-gate error classification in `resolve_episode()`, and mid-transfer pause/cancel preservation in `DownloadWorker`.
