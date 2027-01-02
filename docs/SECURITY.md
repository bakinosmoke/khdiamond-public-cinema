# Security, Privacy & Anonymity Architecture — KhDiamond Cinema v2.0

## Core Security & Anonymity Invariants

1. **Zero Plaintext Secrets in SQLite (`data/khdiamond.db`):**
   - SQLite stores only masked account identifiers (`ab***@example.com`), salted SHA-256 lookup hashes (scoped by `provider:identifier` so KhDiamond and SabayFlix accounts never collide), and opaque vault references (`vault_ref`, `vault_key_ref`).
   - `kh diag` enforces a schema audit verifying zero secret-bearing columns exist in SQLite.

2. **AES-256-GCM + Scrypt Encrypted Vault (`data/vault.json`):**
   - Account passwords, SabayFlix credentials, and reusable KhDiamond session cookies are encrypted individually with random 96-bit nonces and authenticated AAD (`AES-256-GCM` + `Scrypt n=16384, r=8, p=1`).
   - Written atomically via `os.replace` with `0600` POSIX permissions.

3. **Opaque Anonymous Artwork Proxy (`/api/v1/artwork/media/{media_id}/{kind}`):**
   - Public web pages never load images directly from `khdiamond.net`, `sabayflix.net`, `cdn-sg.sf-api.net`, or `image.tmdb.org`, and never pass upstream URLs in `<img src>` query strings when a `media_id` is present.
   - The server resolves `media_id` -> upstream URL internally, validates the hostname against `ALLOWED_ARTWORK_HOSTS` + `is_safe_http_url` (blocking private/loopback/link-local SSRF and HTTP redirects), transcodes to crisp HiDPI WebP (`480px`/`640px`/`1280px`), and caches in RAM (`32 MiB`) + disk (`140 MiB`).

4. **Hidden API Schema & Redacted Public JSON:**
   - Swagger UI (`/docs`), ReDoc (`/redoc`), and OpenAPI schema (`/openapi.json`) are **disabled by default** (`KHDIAMOND_ENABLE_API_DOCS=0`).
   - `GET /api/v1/catalog/scans` and all `/api/v1/accounts`, `/api/v1/plan`, `/api/v1/queue`, `/api/v1/diagnostics`, `/api/v1/scan`, `/api/v1/metadata/fetch`, and `/api/v1/library/reconcile` endpoints require admin authentication (`HTTP 401` to anonymous callers).
   - Unauthenticated public responses from `/api/v1/catalog`, `/api/v1/media/{id}`, and `/api/v1/library` redact `canonical_url`, `files[].file_path`, `artwork[].remote_url`, `artwork[].local_path`, and `episodes[].canonical_url`.
   - Public UI contains **zero** `/admin` links, **zero** account pool counts/emails, and **zero** raw filesystem paths.

5. **Constant-Time Auth & Brute-Force Rate Limiting:**
   - Bearer token and admin password verification use `hmac.compare_digest`.
   - Admin unlock sessions (`adm_<payload>.<hmac-sha256>`) expire after 24 hours.
   - `POST /api/v1/auth/admin/unlock` enforces a sliding-window per-IP rate limiter (`5` failed attempts within `300s` -> `HTTP 429 Too Many Requests` with `Retry-After`).

6. **Hardened HTTP Headers & Error Scrubbing:**
   - Every response sets:
     - `X-Content-Type-Options: nosniff`
     - `X-Frame-Options: SAMEORIGIN`
     - `Referrer-Policy: no-referrer`
     - `Permissions-Policy: camera=(), microphone=(), geolocation=(), interest-cohort=()`
     - `X-Robots-Tag: noindex, nofollow`
   - Unhandled server exceptions return generic `{"detail": "Internal server error"}` (`HTTP 500`) without leaking stack traces or server paths; logs scrub passwords, JWTs, cookies, nonces, and raw emails.

---

## Production & Public Internet Hardening Checklist
- **Change `KHDIAMOND_ADMIN_PASSWORD`** from the local default (`1122`) to a strong 16+ character secret whenever running on shared Wi-Fi or a public tunnel/VPS.
- **Set `KHDIAMOND_API_TOKEN`** to a random 32+ byte secret (`python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`).
- **Use HTTPS (TLS)** via Cloudflare Tunnel, Caddy, or Nginx if exposing the web app outside your trusted local Wi-Fi, and set `KHDIAMOND_CORS_ORIGINS` explicitly to your HTTPS domain.
- **Keep `KHDIAMOND_ENABLE_API_DOCS=0`** in production.
- **Never commit** `.env`, `data/`, `vault.json`, `*.key`, `*.db`, `.accounts/`, `config.ini`, `KhDiamond_Library/`, or `*.zip` (enforced by `.gitignore`).
