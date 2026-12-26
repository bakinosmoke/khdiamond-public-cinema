# Security & Threat Model — KhDiamond Premium vNext

## Core Security Invariants
1. **Zero Plaintext Secrets in SQLite**: The SQLite database (`data/khdiamond.db`) stores only masked emails (`ab***@example.com`), salted/SHA-256 identifier hashes, and opaque vault references (`vault_ref`, `vault_key_ref`). `DiagnosticsService` enforces a schema audit checking for secret column violations.
2. **AES-256-GCM Encrypted Vault**: Account passwords and reusable session cookies are encrypted individually with random 96-bit nonces and authenticated AAD using AES-256-GCM + Scrypt (`n=16384, r=8, p=1`) in `data/vault.json` with atomic `os.replace` writes and `0600` POSIX permissions.
3. **Local-Only API Boundary**: `kh api serve` binds to `127.0.0.1` by default, enforces constant-time bearer token verification (`hmac.compare_digest`) on all `/api/v1/*` routes (including `/api/v1/events` and `/api/v1/diagnostics/backup`), and uses an explicit CORS allowlist (never `*`).
4. **Authorized Access Only**: Automatic account assignment only selects accounts with independently observed `CONFIRMED` or `IN_LIBRARY` access mappings. HTTP 401/login redirects immediately invalidate sessions and transition jobs to `NEEDS_REAUTH`; HTTP 403/wallet gates immediately transition jobs to `UNAVAILABLE` and record `AccessState.DENIED` without rotating blindly.
5. **URL & Redirect Validation**: Every catalog, metadata, embed, and playlist URL is validated against `khdiamond.net` and checked after redirects; private/loopback IP targets and embedded URL credentials are rejected.
6. **Log & Debug Redaction**: Passwords, cookies, nonces, stream tokens, and raw emails are scrubbed before logging, error persistence, or debug HTML snapshots (`redact_html_for_debug`).

## Deployment Hardening Checklist
- Always set `KHDIAMOND_API_TOKEN` to a random 32+ byte secret instead of relying on the local development fallback.
- Optionally set `KHDIAMON_VAULT_PASSPHRASE` to protect `data/vault.json` with a user passphrase rather than the local `.vault_master.key` file.
- Never bind `kh api serve` to `0.0.0.0` on untrusted networks without a TLS reverse proxy and strong bearer token.
- Never commit `data/`, `vault.json`, `.vault_master.key`, `accounts.txt`, or `*.db` files.
