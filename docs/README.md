# Implementation and command reference

The user-facing installation guide, command reference, architecture overview,
test instructions and release notes are maintained in the repository-root
[`README.md`](../README.md). Security and credential handling limitations are
documented in [`security.md`](security.md).

## Package layout

- `src/khdiamon/accounts.py` — account metadata, enabled pool membership and
  external credential-file attachment.
- `src/khdiamon/catalog.py` — canonical movie URLs, catalog parsing and dynamic
  pagination.
- `src/khdiamon/network.py` — authenticated sessions and player/embed/HLS
  resolution.
- `src/khdiamon/download.py` — bounded asynchronous media-segment downloads,
  checksum-verified resume and output replacement.
- `src/khdiamon/queue.py` — persistent sequential queue and retry policy.
- `src/khdiamon/store.py` — SQLite completion history with quality-specific keys.
- `src/khdiamon/security.py` — safe URL checks, error scrubbing, permission and
  atomic-write helpers.
- `src/khdiamon/cli/` — interactive and non-interactive interfaces.

## Offline verification

Run `sh scripts/run_tests.sh`. The suite uses in-process `curl_cffi` stubs and
performs no live website requests. See `audit_report.html` for the latest
source-line execution report; the report is not a live-site compatibility
claim.
