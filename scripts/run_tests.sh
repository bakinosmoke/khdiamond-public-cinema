#!/usr/bin/env bash
# run_tests.sh — run the Khdiamon Downloader Premium test suite offline.
#
# Environment guarantees (set -euo pipefail):
#   PYTHONDONTWRITEBYTECODE=1  no .pyc files are written
#   PYTHONHASHSEED=0         deterministic hash ordering
#   KH_AUDIT_OFFLINE=1       audit path only looks at the local checkout
#   pytest: no cache provider, no seleniumbase plugin
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
export PYTHONHASHSEED=0
export KH_AUDIT_OFFLINE=1

cd "$(dirname "$0")/.."

python3 -m pytest -q -p no:cacheprovider -p no:seleniumbase
